from __future__ import annotations

import json
import logging
import os
import string
from typing import Any
from PySide6 import QtCore
import numpy as np
import pandas as pd

from .noun_extractor import extract_nouns, _SKIP_WORDS
from .analysis import get_category_keyword

try:
    from sentence_transformers import SentenceTransformer
    from sklearn.metrics.pairwise import cosine_similarity
    from sklearn.manifold import TSNE
    AI_AVAILABLE = True
except ImportError:
    SentenceTransformer = None
    cosine_similarity = None
    TSNE = None
    AI_AVAILABLE = False

_LOGGER = logging.getLogger(__name__)

SIMILARITY_DEDUP_THRESHOLD = 0.85
TIME_WEIGHT = 0.1
TIME_CLUSTER_WINDOW = 0.05
STRONG_SIMILARITY = 0.95
NEXT_SIMILARITY = 0.90
FALLBACK_SIMILARITY = 0.85

class SemanticEngine(QtCore.QThread):
    """
    Background worker for AI semantic analysis.
    Handles model loading, embedding generation, and logical operations.
    """
    
    finished_analysis = QtCore.Signal(object, object) # df, embeddings
    error_occurred = QtCore.Signal(str)
    progress_update = QtCore.Signal(str)
    
    def __init__(self, markers: list[Any], dictionary_path: str, model_path: str):
        super().__init__()
        self.markers = markers
        self.dictionary_path = dictionary_path
        self.model_path = model_path
        
        self.expansion_dict: dict[str, str] = {}
        self.model = None
        self.df: pd.DataFrame | None = None
        self.embeddings = None
        
    def run(self):
        if not AI_AVAILABLE:
            self.error_occurred.emit("Brak wymaganych bibliotek (sentence-transformers, sklearn).")
            return

        try:
            # 1. Load dictionary
            self.progress_update.emit("Ładowanie słownika...")
            self._load_dictionary()

            # 2. Load model
            self.progress_update.emit("Ładowanie modelu AI (to może chwilę potrwać)...")
            self._load_model()
            
            # 3. Preprocessing
            self.progress_update.emit("Przetwarzanie markerów...")
            texts, expanded_texts, weighted_texts, original_indices, times = self._preprocess_markers()
            
            if not texts:
                self.error_occurred.emit("Brak markerów do analizy.")
                return

            # 4. Generate Embeddings
            self.progress_update.emit(f"Generowanie wektorów dla {len(texts)} markerów...")
            if self.model is None:
                raise RuntimeError("Model AI nie został załadowany")
            embeddings = self.model.encode(weighted_texts, show_progress_bar=False)

            # Add time as a feature for map generation (chmura)
            time_values = np.array(times, dtype=float)
            time_mask = np.isfinite(time_values)
            if time_values.size and time_mask.any():
                time_min = float(np.nanmin(time_values))
                time_max = float(np.nanmax(time_values))
                time_span = max(time_max - time_min, 0.0)
                if time_span > 0:
                    time_norm = (time_values - time_min) / time_span
                else:
                    time_norm = np.zeros_like(time_values)
            else:
                time_norm = np.zeros_like(time_values)

            time_feature = (time_norm.reshape(-1, 1) * TIME_WEIGHT).astype(float)
            embeddings_for_map = np.concatenate([embeddings, time_feature], axis=1)
            
            # 5. t-SNE reduction for visualization
            self.progress_update.emit("Obliczanie mapy 2D...")
            n_samples = len(texts)
            
            if n_samples < 2:
                # Too few samples for t-SNE
                coords_2d = np.zeros((n_samples, 2))
            else:
                # Perplexity must be less than n_samples
                # We try to target 30, but scale down for small datasets
                perp = min(30, n_samples - 1)
                # Ensure perplexity is at least 1 (though n_samples >= 2 implies perp >= 1)
                if perp < 1: perp = 1
                
                if TSNE is None:
                    raise RuntimeError("Brak biblioteki sklearn.manifold.TSNE")
                tsne = TSNE(n_components=2, perplexity=perp, random_state=42, init='random', learning_rate=200.0)
                coords_2d = tsne.fit_transform(embeddings_for_map)
            
            # Force identical expanded texts to share the same coordinates
            if len(expanded_texts) > 1:
                coord_map: dict[str, list[int]] = {}
                for idx, exp_text in enumerate(expanded_texts):
                    coord_map.setdefault(exp_text, []).append(idx)
                for exp_text, idxs in coord_map.items():
                    if len(idxs) > 1:
                        mean_x = float(np.mean(coords_2d[idxs, 0]))
                        mean_y = float(np.mean(coords_2d[idxs, 1]))
                        coords_2d[idxs, 0] = mean_x
                        coords_2d[idxs, 1] = mean_y

            # 6. Build DataFrame
            self.df = pd.DataFrame({
                'original_index': original_indices, # Index in self.markers
                'text': texts,
                'expanded': expanded_texts,
                'time': times,
                'x': coords_2d[:, 0],
                'y': coords_2d[:, 1],
            })
            # Store raw embeddings for nearest neighbor search
            self.embeddings = embeddings
            
            self.progress_update.emit("Gotowe.")
            self.finished_analysis.emit(self.df, self.embeddings)
            
        except Exception as e:
            _LOGGER.exception("AI Analysis failed")
            self.error_occurred.emit(str(e))

    def _load_dictionary(self):
        if os.path.exists(self.dictionary_path):
            with open(self.dictionary_path, 'r', encoding='utf-8') as f:
                self.expansion_dict = json.load(f)
        else:
            _LOGGER.warning(f"Słownik nie znaleziony: {self.dictionary_path}")

    def _load_model(self):
        if not os.path.exists(self.model_path):
            raise FileNotFoundError(f"Model nie znaleziony w: {self.model_path}")
        if SentenceTransformer is None:
            raise RuntimeError("Brak biblioteki sentence-transformers")
        self.model = SentenceTransformer(self.model_path)

    def _preprocess_markers(self) -> tuple[list[str], list[str], list[str], list[int], list[float]]:
        """
        Returns (original_names, expanded_display_names, expanded_weighted_names, original_indices, times)
        """
        texts = []
        expanded = []
        weighted = []
        indices = []
        times = []
        
        for i, marker in enumerate(self.markers):
            name = getattr(marker, 'name', '')
            # Always include markers to keep indices aligned with original list, 
            # even if empty (they will just be ignored in map or mapped to 0 vector)
            # BUT existing code skipped them.
            # If we change this, we must ensure embedder handles empty string.
            if not name:
                name = " "
            
            # Basic cleanup
            clean_name = name.strip()
            
            # Expand
            exp_text, weighted_text = self._expand_text(clean_name)
            
            marker_time = self._extract_marker_time(marker, i)

            texts.append(clean_name)
            expanded.append(exp_text)
            weighted.append(weighted_text)
            indices.append(i)
            times.append(marker_time)
            
        return texts, expanded, weighted, indices, times

    def _extract_marker_time(self, marker: Any, fallback_index: int) -> float:
        raw_time = getattr(marker, 'start_time', None)
        if raw_time is None:
            return float(fallback_index)

        if isinstance(raw_time, (int, float)):
            return float(raw_time)

        raw_str = str(raw_time).strip()
        if not raw_str:
            return float(fallback_index)

        if raw_str.isdigit():
            return float(raw_str)

        # Try to parse timecode-like strings HH:MM:SS:FF or MM:SS:FF
        parts = raw_str.split(":")
        try:
            nums = [int(p) for p in parts]
        except ValueError:
            return float(fallback_index)

        if len(nums) == 4:
            hours, minutes, seconds, frames = nums
        elif len(nums) == 3:
            hours = 0
            minutes, seconds, frames = nums
        elif len(nums) == 2:
            hours = 0
            minutes, seconds = nums
            frames = 0
        else:
            return float(fallback_index)

        # Frames are normalized to 1/100s as a simple heuristic
        return float(hours * 3600 + minutes * 60 + seconds + (frames / 100.0))

    def _expand_text(self, text: str) -> tuple[str, str]:
        """Expand abbreviations based on dictionary.

        Returns (expanded_display_text, expanded_weighted_text)
        """
        words = text.split()
        expanded_words = []
        
        ignore_tokens = {"pu", "pd", "u", "ud", "d", "kilka", "x2", "x3", "set"}
        for word in words:
            # Ignore plus separators (e.g., "kubek + pu")
            cleaned = word.replace("+", "")
            cleaned = cleaned.strip(string.punctuation)
            if not cleaned:
                continue
            # Check exact match case-insensitive
            lower = cleaned.lower()
            if lower in ignore_tokens:
                continue
            # Remove basic punctuation for lookup if needed, but simplistic is fine
            if lower in self.expansion_dict:
                expanded_words.append(self.expansion_dict[lower])
            else:
                expanded_words.append(cleaned)
        
        expanded_text = " ".join(expanded_words)

        # Emphasize nouns (~80% weighting) to stabilize semantic grouping
        try:
            nouns = extract_nouns(expanded_text)
        except Exception:
            nouns = []

        # If some nouns are missed, add remaining meaningful tokens as nouns
        tokens = [t.strip(string.punctuation).lower() for t in expanded_text.split()]
        extra_nouns = [t for t in tokens if len(t) > 1 and t not in _SKIP_WORDS]

        merged_nouns: list[str] = []
        for noun in nouns + extra_nouns:
            if noun and noun not in merged_nouns:
                merged_nouns.append(noun)

        if merged_nouns:
            noun_text = " ".join(merged_nouns)
            # 4x nouns + 1x full text ~= 80% noun emphasis
            weighted_text = " ".join([noun_text] * 4 + [expanded_text]).strip()
            return expanded_text, weighted_text

        return expanded_text, expanded_text

def find_nearest_neighbor(
    current_index: int, 
    embeddings: np.ndarray, 
    df: pd.DataFrame,
    direction: int = 1
) -> int | None:
    # Legacy wrapper for single jump
    neighbors = find_neighbors_sorted(current_index, embeddings, df)
    if not neighbors:
         return None
    # neighbors[0] is self.
    if len(neighbors) > 1:
         return neighbors[1]
    return None

def find_neighbors_sorted(
    current_index: int, 
    embeddings: np.ndarray, 
    df: pd.DataFrame
) -> list[int]:
    """
    Returns list of original indices sorted by similarity to current_index.
    First element is current_index itself (sim=1.0).
    """
    if current_index not in df['original_index'].values:
        _LOGGER.warning(f"Index {current_index} not found in AI DataFrame.")
        return []
        
    # Get row where original_index matches
    # Note: df indices might not match embeddings indices if we reset index or slice
    # But here we built df directly from lists so row i has embeddings[i]
    
    # Safest way:
    row_indices = df.index[df['original_index'] == current_index].tolist()
    if not row_indices:
        return []
    
    # Use the first occurrence (should be unique)
    params_idx = row_indices[0] 
    
    # target_vec = embeddings[params_idx] # This is 1D array of shape (384,)
    target_vec = embeddings[params_idx].reshape(1, -1)
    
    # Compute similarity to ALL
    if cosine_similarity is None:
        _LOGGER.warning("Brak biblioteki sklearn.metrics.pairwise.cosine_similarity")
        return []
    _cosine_similarity = cosine_similarity
    _cosine_similarity = cosine_similarity
    sims = _cosine_similarity(target_vec, embeddings)[0]

    # Optional time-aware weighting
    combined_scores = sims.copy()
    time_values = None
    time_span = 0.0
    pivot_time = float('nan')
    if 'time' in df.columns:
        time_values = pd.to_numeric(df['time'], errors='coerce').to_numpy(dtype=float)
        pivot_time = time_values[params_idx] if params_idx < len(time_values) else float('nan')
        if np.isfinite(pivot_time):
            time_min = float(np.nanmin(time_values))
            time_max = float(np.nanmax(time_values))
            time_span = max(time_max - time_min, 0.0)
            if time_span > 0:
                time_scores = 1.0 - (np.abs(time_values - pivot_time) / time_span)
                time_scores = np.clip(time_scores, 0.0, 1.0)
                combined_scores = ((1.0 - TIME_WEIGHT) * sims) + (TIME_WEIGHT * time_scores)
    
    # Sort
    # Enumerate to keep track of row index
    sim_indexed = list(enumerate(combined_scores)) # [(row_idx, score), ...]
    sim_indexed.sort(key=lambda x: x[1], reverse=True)

    # If we have expanded text, group identical expansions right after pivot
    if 'expanded' in df.columns:
        pivot_expanded = df.loc[params_idx, 'expanded']
        if isinstance(pivot_expanded, str) and pivot_expanded:
            same_expanded = []
            rest = []
            for row_idx, score in sim_indexed:
                if row_idx == params_idx:
                    same_expanded.append((row_idx, score))
                    continue
                if df.loc[row_idx, 'expanded'] == pivot_expanded:
                    same_expanded.append((row_idx, score))
                else:
                    rest.append((row_idx, score))
            sim_indexed = same_expanded + rest

    # Deduplicate very similar items
    selected_rows: list[int] = []
    selected_expanded: dict[str, int] = {}
    deduped: list[tuple[int, float]] = []
    for row_idx, score in sim_indexed:
        if row_idx == params_idx:
            deduped.append((row_idx, score))
            selected_rows.append(row_idx)
            exp_text = df.loc[row_idx, 'expanded'] if 'expanded' in df.columns else None
            if isinstance(exp_text, str) and exp_text:
                selected_expanded[exp_text] = row_idx
            continue

        exp_text = df.loc[row_idx, 'expanded'] if 'expanded' in df.columns else None
        if isinstance(exp_text, str) and exp_text and exp_text in selected_expanded:
            continue

        if selected_rows:
            candidate_vec = embeddings[row_idx].reshape(1, -1)
            selected_vecs = embeddings[selected_rows]
            sim_to_selected = cosine_similarity(candidate_vec, selected_vecs)[0]
            best_idx = int(np.argmax(sim_to_selected))
            if sim_to_selected[best_idx] >= SIMILARITY_DEDUP_THRESHOLD:
                if time_values is not None and params_idx < len(time_values):
                    current_time = time_values[params_idx]
                    candidate_time = time_values[row_idx]
                    best_row = selected_rows[best_idx]
                    best_time = time_values[best_row]
                    if np.isfinite(current_time) and np.isfinite(candidate_time) and np.isfinite(best_time):
                        # Only dedup if the candidate is also close in time (avoid dropping distant markers)
                        if time_span > 0:
                            time_window = time_span * 0.05
                            if abs(candidate_time - best_time) <= time_window:
                                continue
                        else:
                            continue
                    else:
                        continue
                else:
                    continue

        deduped.append((row_idx, score))
        selected_rows.append(row_idx)
        if isinstance(exp_text, str) and exp_text:
            selected_expanded[exp_text] = row_idx

    sim_indexed = deduped

    # Tiered traversal: 100% -> 90% -> 85%, each tier expands strong cluster of that pivot
    results: list[int] = []
    visited: set[int] = set()

    def order_by_time(rows: list[int], pivot_row_idx: int) -> list[int]:
        tv = time_values
        if tv is None:
            return rows
        if not np.isfinite(tv[pivot_row_idx]):
            return rows
        pivot_t = tv[pivot_row_idx]
        return sorted(rows, key=lambda r: (abs(tv[r] - pivot_t), tv[r]))

    def add_cluster(pivot_row_idx: int, min_sim: float) -> np.ndarray:
        if cosine_similarity is None:
            return np.zeros(len(embeddings))
        local_sims = _cosine_similarity(embeddings[pivot_row_idx].reshape(1, -1), embeddings)[0]
        rows = [r for r, sim in enumerate(local_sims) if sim >= min_sim]
        rows = order_by_time(rows, pivot_row_idx)
        for r in rows:
            if r in visited:
                continue
            visited.add(r)
            results.append(int(df.iloc[r]['original_index']))
        return local_sims

    # Start with pivot
    visited.add(params_idx)
    results.append(int(df.iloc[params_idx]['original_index']))
    sims_pivot = add_cluster(params_idx, STRONG_SIMILARITY)

    def expand_tier(min_sim: float, base_sims: np.ndarray) -> None:
        candidates = [r for r, sim in enumerate(base_sims) if sim >= min_sim and r not in visited]
        candidates.sort(key=lambda r: base_sims[r], reverse=True)
        for cand in candidates:
            add_cluster(cand, STRONG_SIMILARITY)

    expand_tier(NEXT_SIMILARITY, sims_pivot)
    expand_tier(FALLBACK_SIMILARITY, sims_pivot)

    # Append any remaining nodes (very low similarity), ordered by base similarity
    remaining = [r for r in range(len(sims)) if r not in visited]
    remaining.sort(key=lambda r: sims[r], reverse=True)
    for r in remaining:
        visited.add(r)
        results.append(int(df.iloc[r]['original_index']))

    return results

def find_neighbor_clusters(
    current_index: int,
    embeddings: np.ndarray,
    df: pd.DataFrame
) -> list[list[int]]:
    """
    Returns clusters of original indices.
    Each cluster represents a "pivot" group (>= STRONG_SIMILARITY) in traversal order.
    """
    if current_index not in df['original_index'].values:
        _LOGGER.warning(f"Index {current_index} not found in AI DataFrame.")
        return []

    row_indices = df.index[df['original_index'] == current_index].tolist()
    if not row_indices:
        return []
    params_idx = row_indices[0]

    if cosine_similarity is None:
        _LOGGER.warning("Brak biblioteki sklearn.metrics.pairwise.cosine_similarity")
        return []
    _cosine_similarity = cosine_similarity

    time_values = None
    if 'time' in df.columns:
        time_values = pd.to_numeric(df['time'], errors='coerce').to_numpy(dtype=float)

    category_values: list[str | None] = []
    if 'text' in df.columns:
        text_values = df['text'].astype(str).tolist()
        for text in text_values:
            category_values.append(get_category_keyword(text))
    else:
        category_values = [None] * len(df)

    def order_by_time(rows: list[int], pivot_row_idx: int) -> list[int]:
        tv = time_values
        if tv is None:
            return rows
        if not np.isfinite(tv[pivot_row_idx]):
            return rows
        pivot_t = tv[pivot_row_idx]
        return sorted(rows, key=lambda r: (abs(tv[r] - pivot_t), tv[r]))

    clusters: list[list[int]] = []
    visited: set[int] = set()

    def add_cluster(pivot_row_idx: int) -> np.ndarray:
        local_sims = _cosine_similarity(embeddings[pivot_row_idx].reshape(1, -1), embeddings)[0]
        pivot_category = category_values[pivot_row_idx] if pivot_row_idx < len(category_values) else None
        rows = [r for r, sim in enumerate(local_sims) if sim >= STRONG_SIMILARITY]
        if pivot_category:
            rows = [r for r in rows if category_values[r] == pivot_category]
        rows = order_by_time(rows, pivot_row_idx)
        cluster: list[int] = []
        for r in rows:
            if r in visited:
                continue
            visited.add(r)
            cluster.append(int(df.iloc[r]['original_index']))
        if cluster:
            clusters.append(cluster)
        return local_sims

    visited.add(params_idx)
    sims_pivot = add_cluster(params_idx)

    def expand_tier(min_sim: float, base_sims: np.ndarray) -> None:
        candidates = [r for r, sim in enumerate(base_sims) if sim >= min_sim and r not in visited]
        candidates.sort(key=lambda r: base_sims[r], reverse=True)
        for cand in candidates:
            add_cluster(cand)

    expand_tier(NEXT_SIMILARITY, sims_pivot)
    expand_tier(FALLBACK_SIMILARITY, sims_pivot)

    # Remaining nodes as category-grouped clusters (lowest similarity)
    base_vec = embeddings[params_idx].reshape(1, -1)
    base_sims = _cosine_similarity(base_vec, embeddings)[0]
    remaining = [r for r in range(len(base_sims)) if r not in visited]
    remaining.sort(key=lambda r: base_sims[r], reverse=True)
    if remaining:
        ordered_categories: list[str | None] = []
        grouped: dict[str | None, list[int]] = {}
        for r in remaining:
            cat = category_values[r] if r < len(category_values) else None
            if cat not in grouped:
                grouped[cat] = []
                ordered_categories.append(cat)
            grouped[cat].append(int(df.iloc[r]['original_index']))
        for cat in ordered_categories:
            cluster = grouped.get(cat, [])
            if cluster:
                clusters.append(cluster)

    return clusters
    
    # Map back to original indices
    results = []
    for row_idx_in_matrix, score in sim_indexed:
        orig_idx = df.iloc[row_idx_in_matrix]['original_index']
        results.append(int(orig_idx))
        
    return results

def find_n_nearest(
    current_index: int, 
    embeddings: np.ndarray, 
    df: pd.DataFrame,
    n: int = 5
) -> list[int]:
    if current_index not in df['original_index'].values:
        return []
        
    row_idx = df.index[df['original_index'] == current_index].tolist()
    if not row_idx:
        return []
    row_idx = row_idx[0]
    
    current_vec = embeddings[row_idx].reshape(1, -1)
    if cosine_similarity is None:
        _LOGGER.warning("Brak biblioteki sklearn.metrics.pairwise.cosine_similarity")
        return []
    sims = cosine_similarity(current_vec, embeddings)[0]
    sim_indexed = list(enumerate(sims))
    sim_indexed.sort(key=lambda x: x[1], reverse=True)
    
    # Skip self (first one)
    results = []
    for i in range(1, min(len(sim_indexed), n + 1)):
        idx_in_matrix = sim_indexed[i][0]
        original_idx = df.iloc[idx_in_matrix]['original_index']
        results.append(int(original_idx))
        
    return results
