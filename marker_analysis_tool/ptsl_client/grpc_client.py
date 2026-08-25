from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Iterable

import grpc

from ..ptsl_stubs import PTSL_pb2, PTSL_pb2_grpc
from .config import PTSLConnectionConfig
from .models import Clip, MemoryLocation, MemoryLocationEdit, TimelineLocation, Track

_LOGGER = logging.getLogger(__name__)


class PTSLCommandError(RuntimeError):
    def __init__(self, message: str, *, status: int, details: list[str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.details = details or []

    def __str__(self) -> str:  # pragma: no cover - debug helper
        if not self.details:
            return super().__str__()
        return f"{super().__str__()} (szczegóły: {'; '.join(self.details)})"


@dataclass(slots=True)
class PTSLCommandResult:
    body: dict[str, Any]
    warnings: list[str]
    header: PTSL_pb2.ResponseHeader


class PTSLClient:
    def __init__(self, config: PTSLConnectionConfig) -> None:
        self._config = config
        self._channel: grpc.Channel | None = None
        self._stub: PTSL_pb2_grpc.PTSLStub | None = None
        self._session_id: str | None = None

    @property
    def session_id(self) -> str | None:
        return self._session_id

    def connect(self) -> None:
        if self._channel is not None:
            return

        # Increased limits for large sessions (100MB should handle most cases)
        options = [
            ("grpc.max_send_message_length", 100 * 1024 * 1024),
            ("grpc.max_receive_message_length", 100 * 1024 * 1024),
            ("grpc.keepalive_time_ms", 30000),
            ("grpc.keepalive_timeout_ms", 10000),
        ]
        _LOGGER.debug("Opening gRPC channel to %s", self._config.address)
        self._channel = grpc.insecure_channel(self._config.address, options=options)
        self._stub = PTSL_pb2_grpc.PTSLStub(self._channel)

    def close(self) -> None:
        if self._channel is not None:
            _LOGGER.debug("Closing gRPC channel")
            self._channel.close()
            self._channel = None
            self._stub = None

    def register_connection(self) -> str:
        body = {
            "company_name": self._config.company_name,
            "application_name": self._config.application_name,
        }
        result = self._execute("CId_RegisterConnection", body, include_session=False)
        session_id = result.body.get("session_id")
        if not session_id:
            raise PTSLCommandError("RegisterConnection did not return a session id", status=result.header.status)

        self._session_id = session_id
        return session_id

    def host_ready_check(self) -> bool:
        result = self._execute("CId_HostReadyCheck", {}, include_session=False)
        return bool(result.body.get("is_host_ready", True))

    def get_memory_locations(self, *, limit: int = 0, offset: int = 0) -> list[MemoryLocation]:
        body: dict[str, Any] = {}
        if limit or offset:
            body["pagination_request"] = {"limit": limit, "offset": offset}

        result = self._execute("CId_GetMemoryLocations", body, timeout=5)
        markers = [
            MemoryLocation.from_mapping(item)
            for item in result.body.get("memory_locations", [])
        ]
        return markers

    def edit_memory_location(self, edit: MemoryLocationEdit) -> None:
        payload = edit.to_payload()
        self._execute("CId_EditMemoryLocation", payload)

    def get_timeline_selection(self) -> dict[str, Any]:
        """Get current timeline selection including play_start_marker_time (playhead position)."""
        body = {"location_type": "TLType_Samples"}
        result = self._execute("CId_GetTimelineSelection", body, timeout=5)
        return result.body

    def get_edit_selection(self) -> tuple[int, int]:
        """Get current edit selection in samples.
        
        Returns:
            Tuple of (in_time, out_time) in samples.
            Returns (0, 0) if no selection.
        """
        body = {"location_type": "TLType_Samples"}
        result = self._execute("CId_GetEditSelection", body)
        in_time = int(result.body.get("in_time", "0"))
        out_time = int(result.body.get("out_time", "0"))
        return (in_time, out_time)

    def clear(self) -> None:
        """Clear (delete) the current selection on the timeline."""
        self._execute("CId_Clear", {})

    def select_all_tracks(self) -> list[str]:
        """Select all tracks in the session.
        
        Returns:
            List of track names that were selected.
        """
        tracks = self.get_track_list()
        track_names = [t.name for t in tracks if t.track_type not in ('TT_MasterFader', 'TT_Video')]
        if track_names:
            self.select_tracks_by_name(track_names)
        return track_names

    def get_session_sample_rate_value(self) -> int:
        """Get the session sample rate as an integer (e.g., 48000)."""
        result = self._execute("CId_GetSessionSampleRate", {})
        sr_str = result.body.get("sample_rate", "SR_48000")
        # Parse "SR_48000" -> 48000
        try:
            return int(sr_str.replace("SR_", ""))
        except ValueError:
            return 48000

    def delete_clips_outside_selection(self, selection_start: int, selection_end: int) -> None:
        """Delete all clips outside the given selection range.
        
        This will:
        1. Select all tracks
        2. Set selection from 0 to selection_start and clear
        3. Set selection from selection_end to end of session and clear
        4. Restore original selection
        
        Args:
            selection_start: Start of selection to keep (in samples)
            selection_end: End of selection to keep (in samples)
        """
        if selection_start >= selection_end:
            return  # No valid selection to preserve
        
        # Get all track names for selection
        track_names = self.select_all_tracks()
        if not track_names:
            return
        
        # Calculate end of session (use a very large value - 24h at 48kHz is ~4 billion samples)
        sample_rate = self.get_session_sample_rate_value()
        session_end = sample_rate * 60 * 60 * 24  # 24 hours max
        
        # Step 1: Delete clips BEFORE selection_start
        if selection_start > 0:
            self.set_timeline_selection(
                in_time=str(0),
                out_time=str(selection_start)
            )
            try:
                self.clear()
            except Exception:
                pass  # Ignore if nothing to clear
        
        # Step 2: Delete clips AFTER selection_end
        if selection_end < session_end:
            self.set_timeline_selection(
                in_time=str(selection_end),
                out_time=str(session_end)
            )
            try:
                self.clear()
            except Exception:
                pass  # Ignore if nothing to clear
        
        # Step 3: Restore original selection (without changing playhead)
        self.set_timeline_selection(
            in_time=str(selection_start),
            out_time=str(selection_end)
        )

    def get_track_list(self, *, page_size: int = 200) -> list[Track]:
        tracks: list[Track] = []
        offset = 0

        while True:
            body: dict[str, Any] = {
                "pagination_request": {"limit": page_size, "offset": offset},
                "track_filter_list": [
                    {
                        "filter": "TLFilter_All",
                        "is_inverted": False,
                    }
                ],
                "is_filter_list_additive": True,
            }
            result = self._execute("CId_GetTrackList", body)
            chunk = [item for item in (Track.from_mapping(entry) for entry in result.body.get("track_list", [])) if item is not None]
            tracks.extend(chunk)

            pagination = result.body.get("pagination_response") or {}
            total = pagination.get("total")
            offset += page_size
            if total is None or offset >= int(total):
                break
            if not chunk:
                break

        return tracks

    def get_clip_list(self, *, page_size: int = 200) -> list[Clip]:
        clips: list[Clip] = []
        offset = 0

        while True:
            body: dict[str, Any] = {"pagination_request": {"limit": page_size, "offset": offset}}
            result = self._execute("CId_GetClipList", body)
            entries = result.body.get("clips")
            if entries is None:
                entries = result.body.get("clip_list", [])
            chunk = [item for item in (Clip.from_mapping(entry) for entry in entries) if item is not None]
            clips.extend(chunk)

            pagination = result.body.get("pagination_response") or {}
            total = pagination.get("total")
            offset += page_size
            if total is None or offset >= int(total):
                break
            if not chunk:
                break

        return clips

    def get_time_as_type(self, location: TimelineLocation, target_time_type: str) -> TimelineLocation:
        body = {
            "location": location.to_payload(),
            "time_type": target_time_type,
        }
        result = self._execute("CId_GetTimeAsType", body)
        converted = TimelineLocation.from_mapping(result.body.get("converted_location"))
        return converted or location

    def create_memory_location(
        self,
        *,
        name: str,
        start_time: str,
        number: int | None = None,
        time_properties: str | None = "TP_Marker",
        comments: str | None = None,
        color_index: int | None = None,
        location: str | None = "MarkerLocation_NamedRuler",
        track_name: str | None = "Markers",
    ) -> None:
        body: dict[str, Any] = {
            "name": name,
            "start_time": start_time,
        }
        if number is not None:
            body["number"] = number
        if time_properties is not None:
            body["time_properties"] = time_properties
        if comments is not None:
            body["comments"] = comments
        if color_index is not None:
            body["color_index"] = color_index
        if location is not None:
            body["location"] = location
        if track_name is not None and location == "MarkerLocation_NamedRuler":
            body["track_name"] = track_name

        self._execute("CId_CreateMemoryLocation", body)

    def select_memory_location(self, number: int) -> None:
        """Select memory location by number. This will scroll the view to the marker."""
        body = {"number": number}
        # Timeout of 2s: deleted/missing markers cause PT to respond slowly (~8s before).
        # 2s caps the per-miss wait so cascading skips stay fast.
        self._execute("CId_SelectMemoryLocation", body, timeout=2)

    def get_session_name(self) -> str:
        """Get the name of the current Pro Tools session."""
        try:
            # Export minimal session info to get the session name
            session_info = self.export_session_info_as_text(
                include_clip_list=False,
                include_file_list=False,
                include_markers=False,
                include_track_edls=False
            )
            
            # Parse session name from the info text
            # Format typically: "SESSION NAME:  SessionName"
            for line in session_info.split('\n'):
                if 'SESSION NAME:' in line.upper():
                    parts = line.split(':', 1)
                    if len(parts) == 2:
                        return parts[1].strip()
            
            return ""
        except Exception:
            return ""

    def select_tracks_by_name(self, track_names: list[str]) -> dict[str, Any]:
        """Select tracks by their names.
        
        Args:
            track_names: List of track names to select
            
        Returns:
            Response body with selected tracks info
        """
        body = {
            "track_names": track_names,
            "selection_mode": "SMode_Set",  # Replace current selection
        }
        result = self._execute("CId_SelectTracksByName", body)
        return result.body
    
    def set_timeline_selection(
        self,
        *,
        in_time: str | None = None,
        out_time: str | None = None,
        play_start_marker_time: str | None = None,
    ) -> None:
        """Set timeline selection (cursor position and in/out points).
        
        Args:
            in_time: Start time in samples (e.g., "0")
            out_time: End time in samples
            play_start_marker_time: Playhead/cursor position in samples
        """
        body: dict[str, Any] = {
            "location_type": "TLType_Samples"
        }
        
        # Pro Tools requires all time fields to be present
        # Use sensible defaults if not provided
        effective_in = str(in_time) if in_time is not None else "0"
        effective_out = str(out_time) if out_time is not None else effective_in
        effective_play = str(play_start_marker_time) if play_start_marker_time is not None else effective_in
        
        body["in_time"] = effective_in
        body["out_time"] = effective_out
        body["play_start_marker_time"] = effective_play
        body["pre_roll_start_time"] = effective_in
        body["post_roll_stop_time"] = effective_out
        body["pre_roll_enabled"] = "TB_False"
        body["post_roll_enabled"] = "TB_False"
            
        self._execute("CId_SetTimelineSelection", body)

    def get_session_name(self) -> str:
        """Get the current session name (returns full path if session is saved)."""
        result = self._execute("CId_GetSessionName", {})
        return result.body.get("session_name", "")

    def get_session_path(self) -> str:
        """Get the full path to the current Pro Tools session file.
        
        Returns:
            Full path to the .ptx session file, or empty string if session is not saved.
        """
        result = self._execute("CId_GetSessionPath", {})
        # Response: {"session_path": {"info": {"is_online": false}, "path": "/path/to/session.ptx"}}
        session_path_obj = result.body.get("session_path", {})
        return session_path_obj.get("path", "")

    def export_session_info_as_text(
        self,
        *,
        include_track_edls: bool = False,
        include_clip_list: bool | None = None,
        include_file_list: bool | None = None,
        include_markers: bool | None = None,
        track_list_type: str | None = None,
        location_type: str | None = None,
        output_type: str = "ESIOType_String",
    ) -> str:
        body: dict[str, Any] = {
            "include_track_edls": include_track_edls,
            "output_type": output_type,
        }
        if include_clip_list is not None:
            body["include_clip_list"] = include_clip_list
        if include_file_list is not None:
            body["include_file_list"] = include_file_list
        if include_markers is not None:
            body["include_markers"] = include_markers
        if track_list_type:
            body["track_list_type"] = track_list_type
        if location_type:
            body["location_type"] = location_type

        result = self._execute("CId_ExportSessionInfoAsText", body, timeout=120)
        session_info = result.body.get("session_info", "")
        _LOGGER.debug(f"ExportSessionInfoAsText returned {len(str(session_info))} chars")
        if not session_info:
            _LOGGER.warning("ExportSessionInfoAsText returned empty session_info")
        return str(session_info) if session_info is not None else ""

    def get_transport_state(self) -> str:
        """Get current transport state (e.g. TS_TransportPlaying, TS_TransportStopped)."""
        result = self._execute("CId_GetTransportState", {}, timeout=3)
        return result.body.get("current_setting", "TS_TransportStopped")

    def get_transport_armed(self) -> bool:
        """Return True when transport is armed for recording."""
        result = self._execute("CId_GetTransportArmed", {}, timeout=3)
        return bool(result.body.get("is_transport_armed", False))

    def get_session_sample_rate(self) -> int:
        """Get the session sample rate."""
        result = self._execute("CId_GetSessionSampleRate", {})
        sr_value = result.body.get("sample_rate", 48000)
        # Handle enum string like 'SR_48000'
        if isinstance(sr_value, str) and sr_value.startswith('SR_'):
            return int(sr_value.replace('SR_', ''))
        return int(sr_value)

    def _execute(
        self,
        command_enum: str,
        body: dict[str, Any] | None,
        *,
        include_session: bool = True,
        timeout: float | None = None,
    ) -> PTSLCommandResult:
        if self._stub is None:
            self.connect()
        assert self._stub is not None

        command_id = PTSL_pb2.CommandId.Value(command_enum)

        header = PTSL_pb2.RequestHeader(
            command=command_id,
            version=self._config.version,
            version_minor=self._config.version_minor,
            version_revision=self._config.version_revision,
        )

        if include_session and self._session_id:
            header.session_id = self._session_id

        request = PTSL_pb2.Request(
            header=header,
            request_body_json=json.dumps(body or {}),
        )

        try:
            response = self._stub.SendGrpcRequest(request, timeout=timeout)
        except grpc.RpcError as exc:  # pragma: no cover - passthrough for UI to report
            details = exc.details() if hasattr(exc, "details") else None
            message = details or str(exc)
            raise PTSLCommandError(message, status=-1) from exc

        status = response.header.status
        warnings = self._parse_warnings(response.response_error_json)
        body_dict = self._parse_body(response.response_body_json)

        completed_status = {
            PTSL_pb2.TaskStatus.Value("TStatus_Completed"),
            PTSL_pb2.TaskStatus.Value("Completed"),
        }

        if status not in completed_status:
            # Auto-register session if host refuses request without registration
            if (
                status == 4
                and include_session
                and command_enum != "CId_RegisterConnection"
            ):
                try:
                    self.register_connection()
                    return self._execute(
                        command_enum,
                        body,
                        include_session=include_session,
                        timeout=timeout,
                    )
                except Exception:
                    pass

            raise PTSLCommandError(
                f"Polecenie {command_enum} zwróciło status {status}",
                status=status,
                details=warnings,
            )

        return PTSLCommandResult(body=body_dict, warnings=warnings, header=response.header)

    @staticmethod
    def _parse_body(body_json: str) -> dict[str, Any]:
        if not body_json:
            return {}
        try:
            return json.loads(body_json)
        except json.JSONDecodeError:
            _LOGGER.warning("Failed to decode response body: %s", body_json)
            return {}

    @staticmethod
    def _parse_warnings(error_json: str) -> list[str]:
        if not error_json:
            return []
        try:
            error_payload = json.loads(error_json)
        except json.JSONDecodeError:
            _LOGGER.warning("Failed to decode error payload: %s", error_json)
            return [error_json]

        errors = error_payload.get("errors")
        if not isinstance(errors, Iterable):
            return []

        messages: list[str] = []
        for item in errors:
            if isinstance(item, dict):
                message = item.get("command_error_message") or item.get("errorMessage")
                if message:
                    messages.append(str(message))
        return messages

    def get_selected_tracks(self) -> list[Track]:
        """Get list of currently selected tracks in Pro Tools.
        
        Returns:
            List of selected Track objects.
        """
        body: dict[str, Any] = {
            "track_filter_list": [
                {
                    "filter": "TLFilter_Selected",
                    "is_inverted": False,
                }
            ],
            "is_filter_list_additive": True,
        }
        result = self._execute("CId_GetTrackList", body)
        tracks = [
            item for item in (Track.from_mapping(entry) for entry in result.body.get("track_list", []))
            if item is not None
        ]
        return tracks

    def rename_track(self, current_name: str, new_name: str) -> None:
        """Rename a track in Pro Tools.
        
        Args:
            current_name: Current name of the track to rename
            new_name: New name for the track
        """
        body = {
            "current_name": current_name,
            "new_name": new_name,
        }
        self._execute("CId_RenameTargetTrack", body)

    def get_empty_tracks(self) -> list[str]:
        """Get list of empty audio and MIDI track names in the session.
        
        Returns:
            List of audio/MIDI track names that have no clips/regions
        """
        empty_tracks = []
        try:
            tracks = self.get_track_list()
            _LOGGER.debug(f"Checking {len(tracks)} tracks for empty state")
            
            for track in tracks:
                track_name = getattr(track, 'name', None)
                track_type = getattr(track, 'track_type', None)
                
                if not track_name:
                    continue
                    
                # Only delete audio and MIDI tracks - skip aux, master, instrument, etc.
                if track_type not in ('TT_Audio', 'TT_MIDI'):
                    continue
                
                # Check contains_clips attribute if available
                attributes = getattr(track, 'attributes', None)
                if attributes:
                    contains_clips = attributes.get('contains_clips', None)
                    if contains_clips is False:
                        empty_tracks.append(track_name)
                        _LOGGER.debug(f"Track '{track_name}' is empty (contains_clips=False)")
                        continue
                    elif contains_clips is True:
                        continue
                
                # Fallback: use SelectAllClipsOnTrack method
                try:
                    is_empty = self._check_track_is_empty(track_name)
                    if is_empty:
                        empty_tracks.append(track_name)
                        _LOGGER.debug(f"Track '{track_name}' is empty (selection check)")
                except Exception as e:
                    _LOGGER.debug(f"Error checking track '{track_name}': {e}")
                    
        except Exception as e:
            _LOGGER.error(f"Error getting empty tracks: {e}")
        
        _LOGGER.info(f"Found {len(empty_tracks)} empty tracks")
        return empty_tracks

    def _check_track_is_empty(self, track_name: str) -> bool:
        """Check if a track has no clips by selecting all clips on it.
        
        Args:
            track_name: Name of the track
            
        Returns:
            True if track is empty (no clips), False otherwise
        """
        try:
            # First, clear any existing selection by clicking somewhere neutral
            # Then select all clips on the track
            body = {"track_name": track_name}
            self._execute("CId_SelectAllClipsOnTrack", body)
            
            # Get the edit selection to see if anything was selected
            body = {"location_type": "TLType_Samples"}
            result = self._execute("CId_GetTimelineSelection", body)
            
            # Check if there's any selection
            in_time = result.body.get("in_time", "")
            out_time = result.body.get("out_time", "")
            
            # Parse times - if both are same or empty, nothing is selected
            try:
                in_val = int(in_time) if in_time else 0
                out_val = int(out_time) if out_time else 0
                
                # If selection length is 0, track is empty
                if in_val == out_val:
                    return True
                return False
            except (ValueError, TypeError):
                # If we can't parse, assume track is not empty to be safe
                return False
            
        except Exception as e:
            _LOGGER.debug(f"Error in _check_track_is_empty for '{track_name}': {e}")
            return False

    def delete_track(self, track_name: str) -> None:
        """Delete a track by name - just selects it, actual deletion done separately.
        
        Args:
            track_name: Name of the track to delete
        """
        # Just select the track - deletion will be done via menu
        self.select_tracks_by_name([track_name])
    
    def delete_selected_tracks_via_menu(self) -> None:
        """Delete currently selected tracks using Pro Tools menu: Track -> Delete."""
        import subprocess
        import time
        
        # Use osascript to click Track -> Delete menu
        script = '''
        tell application "Pro Tools"
            activate
        end tell
        delay 0.2
        tell application "System Events"
            tell process "Pro Tools"
                click menu item "Delete" of menu "Track" of menu bar 1
            end tell
        end tell
        '''
        subprocess.run(['osascript', '-e', script], check=False)
        time.sleep(0.3)  # Wait for deletion to complete
