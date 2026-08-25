from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(slots=True)
class TimelineLocation:
    location: str
    time_type: str | None = None

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None) -> "TimelineLocation | None":
        if not data:
            return None
        location = data.get("location")
        if location is None:
            return None
        time_type = data.get("time_type")
        return cls(location=str(location), time_type=str(time_type) if time_type is not None else None)

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"location": self.location}
        if self.time_type:
            payload["time_type"] = self.time_type
        return payload



@dataclass(slots=True)
class MemoryLocationProperties:
    zoom_settings: bool | None = None
    pre_post_roll_times: bool | None = None
    track_visibility: bool | None = None
    track_heights: bool | None = None
    group_enables: bool | None = None
    window_configuration: bool | None = None
    window_configuration_index: int | None = None
    window_configuration_name: str | None = None
    venue_snapshot_index: int | None = None
    venue_snapshot_name: str | None = None

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None) -> "MemoryLocationProperties | None":
        if not data:
            return None
        return cls(
            zoom_settings=data.get("zoom_settings"),
            pre_post_roll_times=data.get("pre_post_roll_times"),
            track_visibility=data.get("track_visibility"),
            track_heights=data.get("track_heights"),
            group_enables=data.get("group_enables"),
            window_configuration=data.get("window_configuration"),
            window_configuration_index=data.get("window_configuration_index"),
            window_configuration_name=data.get("window_configuration_name"),
            venue_snapshot_index=data.get("venue_snapshot_index"),
            venue_snapshot_name=data.get("venue_snapshot_name"),
        )

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        for field_name in (
            "zoom_settings",
            "pre_post_roll_times",
            "track_visibility",
            "track_heights",
            "group_enables",
            "window_configuration",
            "window_configuration_index",
            "window_configuration_name",
            "venue_snapshot_index",
            "venue_snapshot_name",
        ):
            value = getattr(self, field_name)
            if value is not None:
                payload[field_name] = value
        return payload


@dataclass(slots=True)
class MemoryLocation:
    number: int
    name: str
    start_time: str
    end_time: str | None
    time_properties: str | None
    reference: str | None
    properties: MemoryLocationProperties | None
    comments: str | None
    location: str | None
    track_name: str | None
    color_index: int | None

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "MemoryLocation":
        return cls(
            number=int(data.get("number", 0)),
            name=str(data.get("name", "")),
            start_time=str(data.get("start_time", "")),
            end_time=data.get("end_time"),
            time_properties=data.get("time_properties"),
            reference=data.get("reference"),
            properties=MemoryLocationProperties.from_mapping(data.get("general_properties")),
            comments=data.get("comments"),
            location=data.get("location"),
            track_name=data.get("track_name"),
            color_index=data.get("color_index"),
        )

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "number": self.number,
            "name": self.name,
            "start_time": self.start_time,
        }
        if self.end_time is not None:
            payload["end_time"] = self.end_time
        if self.time_properties is not None:
            payload["time_properties"] = self.time_properties
        if self.reference is not None:
            payload["reference"] = self.reference
        if self.properties is not None:
            props = self.properties.to_payload()
            if props:
                payload["general_properties"] = props
        if self.comments is not None:
            payload["comments"] = self.comments
        if self.location is not None:
            payload["location"] = self.location
        if self.track_name is not None:
            payload["track_name"] = self.track_name
        if self.color_index is not None:
            payload["color_index"] = self.color_index
        return payload


@dataclass(slots=True)
class MemoryLocationEdit:
    number: int
    name: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    time_properties: str | None = None
    reference: str | None = None
    comments: str | None = None
    location: str | None = None
    track_name: str | None = None
    color_index: int | None = None
    general_properties: MemoryLocationProperties | None = None

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"number": self.number}
        for field_name in (
            "name",
            "start_time",
            "end_time",
            "time_properties",
            "reference",
            "comments",
            "location",
            "track_name",
            "color_index",
        ):
            value = getattr(self, field_name)
            if value is not None:
                payload[field_name] = value

        if self.general_properties is not None:
            props = self.general_properties.to_payload()
            if props:
                payload["general_properties"] = props

        return payload

    @classmethod
    def from_marker(cls, marker: MemoryLocation, **changes: Any) -> "MemoryLocationEdit":
        def resolve(field: str, default: Any) -> Any:
            return changes[field] if field in changes else default

        return cls(
            number=marker.number,
            name=resolve("name", marker.name),
            start_time=resolve("start_time", marker.start_time),
            end_time=resolve("end_time", marker.end_time),
            time_properties=resolve("time_properties", marker.time_properties),
            reference=resolve("reference", marker.reference),
            comments=resolve("comments", marker.comments),
            location=resolve("location", marker.location),
            track_name=resolve("track_name", marker.track_name),
            color_index=resolve("color_index", marker.color_index),
            general_properties=resolve("general_properties", marker.properties),
        )


@dataclass(slots=True)
class MediaTimePosition:
    position: int
    time_type: str | None

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None) -> "MediaTimePosition | None":
        if not data:
            return None
        raw_position = data.get("position")
        if raw_position is None:
            return None
        try:
            position = int(raw_position)
        except (TypeError, ValueError):
            return None
        time_type = data.get("time_type")
        return cls(position=position, time_type=str(time_type) if time_type is not None else None)


@dataclass(slots=True)
class Clip:
    clip_id: str
    full_name: str
    root_name: str
    clip_type: str | None
    start_point: MediaTimePosition | None
    end_point: MediaTimePosition | None
    track_name: str | None
    track_id: str | None

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None) -> "Clip | None":
        if not data:
            return None
        clip_id = data.get("clip_id")
        full_name = data.get("clip_full_name") or data.get("full_name")
        root_name = data.get("clip_root_name") or data.get("root_name")
        if full_name is None:
            return None
        track_name = data.get("track_name") or data.get("clip_track_name") or data.get("track")
        track_id = data.get("track_id") or data.get("clip_track_id") or data.get("trackid")

        return cls(
            clip_id=str(clip_id) if clip_id is not None else "",
            full_name=str(full_name),
            root_name=str(root_name) if root_name is not None else str(full_name),
            clip_type=str(data.get("clip_type")) if data.get("clip_type") is not None else None,
            start_point=MediaTimePosition.from_mapping(data.get("start_point")),
            end_point=MediaTimePosition.from_mapping(data.get("end_point")),
            track_name=str(track_name) if track_name is not None else None,
            track_id=str(track_id) if track_id is not None else None,
        )


@dataclass(slots=True)
class Track:
    name: str
    track_type: str | None
    track_id: str | None
    index: int | None
    color: str | None
    attributes: Mapping[str, Any] | None
    timebase: str | None
    track_format: str | None
    parent_folder_name: str | None
    parent_folder_id: str | None

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None) -> "Track | None":
        if not data:
            return None

        raw_name = data.get("name")
        if raw_name is None:
            return None

        attributes: Mapping[str, Any] | None = None
        raw_attributes = data.get("track_attributes")
        if isinstance(raw_attributes, Mapping):
            attributes = raw_attributes

        index_value = data.get("index")
        try:
            index = int(index_value) if index_value is not None else None
        except (TypeError, ValueError):
            index = None

        return cls(
            name=str(raw_name),
            track_type=str(data.get("type")) if data.get("type") is not None else None,
            track_id=str(data.get("id")) if data.get("id") is not None else None,
            index=index,
            color=str(data.get("color")) if data.get("color") is not None else None,
            attributes=attributes,
            timebase=str(data.get("timebase")) if data.get("timebase") is not None else None,
            track_format=str(data.get("format")) if data.get("format") is not None else None,
            parent_folder_name=str(data.get("parent_folder_name"))
            if data.get("parent_folder_name") is not None
            else None,
            parent_folder_id=str(data.get("parent_folder_id")) if data.get("parent_folder_id") is not None else None,
        )
