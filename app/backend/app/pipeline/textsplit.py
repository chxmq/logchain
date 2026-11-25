"""Split documentation into overlapping chunks for retrieval.

Prefers to cut at paragraph, then line, then sentence, then word boundaries,
and only cuts mid-word when a single word is longer than a chunk.
"""

from __future__ import annotations

_SEPARATORS = ("\n\n", "\n", ". ", " ", "")


def _pieces(text: str, size: int, separators: tuple[str, ...]) -> list[str]:
    """Cut ``text`` into pieces of at most ``size``, keeping each separator
    attached to the piece before it so the pieces concatenate back exactly."""
    if len(text) <= size:
        return [text]
    for index, separator in enumerate(separators):
        if separator == "":
            return [text[i:i + size] for i in range(0, len(text), size)]
        if separator in text:
            parts = text.split(separator)
            out: list[str] = []
            for n, part in enumerate(parts):
                piece = part + separator if n < len(parts) - 1 else part
                if not piece:
                    continue
                if len(piece) <= size:
                    out.append(piece)
                else:
                    out.extend(_pieces(piece, size, separators[index + 1:]))
            return out
    return [text]


def split_text(text: str, chunk_size: int = 1000, overlap: int = 200) -> list[str]:
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if not 0 <= overlap < chunk_size:
        raise ValueError("overlap must be in [0, chunk_size)")
    chunks: list[str] = []
    current: list[str] = []
    length = 0
    for piece in _pieces(text, chunk_size, _SEPARATORS):
        if current and length + len(piece) > chunk_size:
            chunks.append("".join(current))
            # Carry the tail of the finished chunk into the next one.
            tail: list[str] = []
            tail_length = 0
            for earlier in reversed(current):
                if tail_length + len(earlier) > overlap:
                    break
                tail.insert(0, earlier)
                tail_length += len(earlier)
            if tail_length + len(piece) > chunk_size:
                tail, tail_length = [], 0
            current, length = tail, tail_length
        current.append(piece)
        length += len(piece)
    if current:
        chunks.append("".join(current))
    return [chunk.strip() for chunk in chunks if chunk.strip()]
