"""GGUF header reader (FR-12.x, §9.2).

A flat folder of 26 files and 69 GB is only usable if you can tell what each file *is* in seconds.
Reading the header does that without loading weights: magic, version, tensor count, and the metadata
key/value table — architecture, context length, quantisation, and whether a vision encoder is present.

Only the metadata is parsed; tensor data is never touched. Strings and arrays are bounds-checked,
because a corrupt header must read as "unreadable", not as a 40 GB allocation.
"""
from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path

GGUF_MAGIC = 0x46554747  # "GGUF" little-endian
MAX_STRING = 1 << 20
MAX_ARRAY = 1 << 22

_U8, _I8, _U16, _I16, _U32, _I32, _F32, _BOOL, _STRING, _ARRAY, _U64, _I64, _F64 = range(13)


class GgufError(ValueError):
    """The file is not a readable GGUF header."""


class _Reader:
    def __init__(self, data: bytes, endian: str = "<") -> None:
        self.data = data
        self.offset = 0
        self.endian = endian

    def take(self, size: int) -> bytes:
        if size < 0 or self.offset + size > len(self.data):
            raise GgufError("header is truncated")
        chunk = self.data[self.offset : self.offset + size]
        self.offset += size
        return chunk

    def unpack(self, fmt: str):
        return struct.unpack(self.endian + fmt, self.take(struct.calcsize(fmt)))[0]

    def string(self) -> str:
        length = self.unpack("Q")
        if length > MAX_STRING:
            raise GgufError(f"string length {length} is implausible")
        return self.take(int(length)).decode("utf-8", "replace")

    def value(self, value_type: int):
        if value_type == _STRING:
            return self.string()
        scalars = {
            _BOOL: ("B", bool),
            _U8: ("B", int),
            _I8: ("b", int),
            _U16: ("H", int),
            _I16: ("h", int),
            _U32: ("I", int),
            _I32: ("i", int),
            _U64: ("Q", int),
            _I64: ("q", int),
            _F32: ("f", float),
            _F64: ("d", float),
        }
        if value_type in scalars:
            fmt, cast = scalars[value_type]
            return cast(self.unpack(fmt))
        if value_type == _ARRAY:
            element_type = self.unpack("I")
            count = self.unpack("Q")
            if count > MAX_ARRAY:
                raise GgufError(f"array length {count} is implausible")
            return [self.value(element_type) for _ in range(count)]
        raise GgufError(f"unknown metadata value type {value_type}")


@dataclass(frozen=True)
class GgufInfo:
    version: int
    tensor_count: int
    metadata_count: int
    architecture: str | None = None
    name: str | None = None
    context_length: int | None = None
    block_count: int | None = None
    embedding_length: int | None = None
    file_type: int | None = None
    parameter_count: int | None = None
    has_vision: bool = False
    big_endian: bool = False
    size_bytes: int = 0
    header_hash: str = ""

    @property
    def quantisation(self) -> str | None:
        if self.file_type is None:
            return None
        # GGUF `general.file_type` enum: 0 F32, 1 F16, 2 Q4_0, ... 15 Q4_K_M ...
        return {
            0: "F32",
            1: "F16",
            2: "Q4_0",
            3: "Q4_1",
            7: "Q8_0",
            8: "Q5_0",
            9: "Q5_1",
            10: "Q2_K",
            11: "Q3_K_S",
            12: "Q3_K_M",
            13: "Q3_K_L",
            14: "Q4_K_S",
            15: "Q4_K_M",
            16: "Q5_K_S",
            17: "Q5_K_M",
            18: "Q6_K",
            19: "IQ2_XXS",
            20: "IQ2_XS",
            21: "Q2_K_S",
            22: "IQ3_XS",
            23: "IQ3_XXS",
            24: "IQ1_S",
            25: "IQ4_NL",
            26: "IQ3_S",
            27: "IQ3_M",
            28: "IQ2_S",
            29: "IQ2_M",
            30: "IQ4_XS",
            31: "IQ1_M",
            32: "BF16",
            33: "Q4_0_4_4",
            34: "Q4_0_4_8",
            35: "Q4_0_8_8",
            36: "TQ1_0",
            37: "TQ2_0",
            38: "MXFP4",
        }.get(int(self.file_type), f"type_{self.file_type}")

    def as_dict(self) -> dict:
        return {
            "arch": self.architecture,
            "name": self.name,
            "context_length": self.context_length,
            "block_count": self.block_count,
            "embedding_length": self.embedding_length,
            "quantisation": self.quantisation,
            "parameter_count": self.parameter_count,
            "has_vision": self.has_vision,
            "big_endian": self.big_endian,
            "tensors": self.tensor_count,
            "version": self.version,
            "size_bytes": self.size_bytes,
            "header_hash": self.header_hash,
        }


def _header_hash(data: bytes, size_bytes: int) -> str:
    digest = hashlib.sha256()
    digest.update(data)
    digest.update(struct.pack("<Q", size_bytes))
    return digest.hexdigest()[:16]


def _as_str(value) -> str | None:
    return value if isinstance(value, str) else None


def read_gguf_header(path: str | Path, *, max_kv: int = 256, hash_bytes: int = 4096) -> GgufInfo:
    path = Path(path)
    size_bytes = path.stat().st_size
    with path.open("rb") as handle:
        head = handle.read(max(hash_bytes, 24))

    if len(head) < 24:
        raise GgufError(f"{path.name}: too small to be GGUF")

    header_hash = _header_hash(head[:hash_bytes], size_bytes)
    if head[:4] != b"GGUF":
        raise GgufError(f"{path.name}: bad magic {head[:4]!r}")

    # GGUF is little-endian by spec, but big-endian files exist (they are produced for big-endian
    # hosts and one is in this folder). The version field is the tell: read as LE it must be 1..3.
    version_le = struct.unpack("<I", head[4:8])[0]
    if version_le in (1, 2, 3):
        endian = "<"
    elif struct.unpack(">I", head[4:8])[0] in (1, 2, 3):
        endian = ">"
    else:
        raise GgufError(f"{path.name}: unreadable GGUF version {version_le:#x}")

    reader = _Reader(head, endian)
    reader.take(4)  # the magic was checked as bytes; endianness does not change it

    version = reader.unpack("I")
    tensor_count = reader.unpack("Q")
    metadata_count = reader.unpack("Q")

    metadata: dict[str, object] = {}
    try:
        for _ in range(min(int(metadata_count), max_kv)):
            key = reader.string()
            value_type = reader.unpack("I")
            metadata[key] = reader.value(value_type)
    except GgufError:
        # The header may run past the bytes sampled; what was read is still useful.
        if not metadata:
            raise

    architecture = _as_str(metadata.get("general.architecture"))
    prefix = f"{architecture}." if architecture else ""

    def number(key: str) -> int | None:
        value = metadata.get(key)
        return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    has_vision = any("vision" in key.lower() for key in metadata) or any(
        key.startswith("clip.") for key in metadata
    )

    return GgufInfo(
        version=int(version),
        tensor_count=int(tensor_count),
        metadata_count=int(metadata_count),
        architecture=architecture,
        name=_as_str(metadata.get("general.name")),
        context_length=number(f"{prefix}context_length"),
        block_count=number(f"{prefix}block_count"),
        embedding_length=number(f"{prefix}embedding_length"),
        file_type=number("general.file_type"),
        parameter_count=number("general.parameter_count"),
        has_vision=has_vision,
        big_endian=endian == ">",
        size_bytes=size_bytes,
        header_hash=header_hash,
    )

