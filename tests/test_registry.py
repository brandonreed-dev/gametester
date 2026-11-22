"""GGUF headers, bundle pairing and the registry file (FR-12.x)."""
from __future__ import annotations

import struct
from pathlib import Path

import pytest

from testerd.registry.bundles import (
    BASE,
    GENERATOR,
    INCOMPLETE,
    UNREADABLE,
    discover,
    summary,
)
from testerd.registry.gguf import GgufError, read_gguf_header
from testerd.registry.registry import DEFAULT_PATH, Registry, RegistryError

MAGIC = 0x46554747


def gguf(
    path: Path,
    metadata: dict | None = None,
    *,
    version: int = 3,
    tensors: int = 0,
    big_endian: bool = False,
) -> Path:
    e = ">" if big_endian else "<"

    def string(text: str) -> bytes:
        data = text.encode("utf-8")
        return struct.pack(e + "Q", len(data)) + data

    metadata = metadata or {}
    out = bytearray()
    out += b"GGUF"
    out += struct.pack(e + "I", version)
    out += struct.pack(e + "Q", tensors)
    out += struct.pack(e + "Q", len(metadata))
    for key, value in metadata.items():
        out += string(key)
        if isinstance(value, bool):
            out += struct.pack(e + "I", 7) + struct.pack(e + "B", int(value))
        elif isinstance(value, int):
            out += struct.pack(e + "I", 4) + struct.pack(e + "I", value)
        elif isinstance(value, str):
            out += struct.pack(e + "I", 8) + string(value)
        elif isinstance(value, list):
            out += struct.pack(e + "I", 9) + struct.pack(e + "I", 8)
            out += struct.pack(e + "Q", len(value)) + b"".join(string(item) for item in value)
        else:
            raise TypeError(value)
    out += b"\x00" * 128  # stand-in for tensor data
    path.write_bytes(bytes(out))
    return path


BASE_METADATA = {
    "general.architecture": "llama",
    "general.name": "Qwen Test 2B",
    "general.file_type": 15,
    "general.parameter_count": 2_000_000_000,
    "llama.context_length": 8192,
    "llama.block_count": 32,
    "llama.embedding_length": 4096,
}


# -- GGUF ---------------------------------------------------------------------------------------

def test_reads_architecture_context_and_quantisation(tmp_path):
    path = gguf(tmp_path / "model.gguf", BASE_METADATA, tensors=291)
    info = read_gguf_header(path)

    assert info.version == 3
    assert info.tensor_count == 291
    assert info.architecture == "llama"
    assert info.name == "Qwen Test 2B"
    assert info.context_length == 8192
    assert info.block_count == 32
    assert info.embedding_length == 4096
    assert info.parameter_count == 2_000_000_000
    assert info.quantisation == "Q4_K_M"
    assert info.has_vision is False
    assert info.size_bytes == path.stat().st_size


def test_detects_a_vision_encoder_from_clip_metadata(tmp_path):
    metadata = dict(BASE_METADATA)
    metadata["clip.has_vision_encoder"] = True
    info = read_gguf_header(gguf(tmp_path / "model.gguf", metadata))
    assert info.has_vision is True


@pytest.mark.parametrize("file_type,name", [(29, "IQ2_M"), (32, "BF16"), (15, "Q4_K_M"), (99, "type_99")])
def test_quantisation_enum_covers_real_files(tmp_path, file_type, name):
    metadata = dict(BASE_METADATA)
    metadata["general.file_type"] = file_type
    info = read_gguf_header(gguf(tmp_path / "model.gguf", metadata))
    assert info.quantisation == name


def test_arrays_do_not_break_the_header(tmp_path):
    metadata = dict(BASE_METADATA)
    metadata["tokenizer.ggml.tokens"] = ["<s>", "hello", "world"]
    metadata["general.quantization_version"] = 2
    info = read_gguf_header(gguf(tmp_path / "model.gguf", metadata))
    assert info.architecture == "llama"
    assert info.context_length == 8192


def test_a_big_endian_header_is_read(tmp_path):
    """One real file in the folder is big-endian; the version field is the tell."""
    path = gguf(
        tmp_path / "be.gguf",
        {"general.architecture": "granite", "granite.context_length": 4096},
        big_endian=True,
    )

    info = read_gguf_header(path)

    assert info.version == 3
    assert info.architecture == "granite"
    assert info.context_length == 4096
    assert info.big_endian is True

    little = gguf(tmp_path / "le.gguf", {"general.architecture": "granite"})
    assert read_gguf_header(little).big_endian is False


def test_rejects_files_that_are_not_gguf(tmp_path):
    text = tmp_path / "fake.gguf"
    text.write_bytes(b"this file is definitely not a gguf model, not even close")
    with pytest.raises(GgufError, match="bad magic"):
        read_gguf_header(text)

    tiny = tmp_path / "tiny.gguf"
    tiny.write_bytes(b"GGUF")
    with pytest.raises(GgufError, match="too small"):
        read_gguf_header(tiny)


def test_header_hash_is_stable_and_size_sensitive(tmp_path):
    first = gguf(tmp_path / "a.gguf", BASE_METADATA)
    second = gguf(tmp_path / "b.gguf", BASE_METADATA)
    assert read_gguf_header(first).header_hash == read_gguf_header(second).header_hash

    third = gguf(tmp_path / "c.gguf", BASE_METADATA)
    third.write_bytes(third.read_bytes() + b"\x00")
    assert read_gguf_header(first).header_hash != read_gguf_header(third).header_hash


# -- registry -----------------------------------------------------------------------------------

def test_the_shipped_registry_loads():
    registry = Registry.load(DEFAULT_PATH)

    assert registry.version == 1
    assert "lofiai_dir" in registry.enabled_providers()
    assert "ollama" in registry.providers
    assert registry.pairing("lofiai_dir") == ("mmproj-", "mtp-")


def test_registry_validation():
    with pytest.raises(RegistryError, match="version"):
        Registry.from_dict({})
    with pytest.raises(RegistryError, match="providers"):
        Registry.from_dict({"version": 1, "providers": []})
    with pytest.raises(RegistryError, match="mapping"):
        Registry.from_dict({"version": 1, "providers": {"x": 3}})
    with pytest.raises(RegistryError, match="unknown provider"):
        Registry.from_dict({"version": 1}).provider("nope")


def test_registry_errors_are_precise(tmp_path):
    missing = tmp_path / "nope.yaml"
    with pytest.raises(RegistryError, match="not found"):
        Registry.load(missing)

    broken = tmp_path / "broken.yaml"
    broken.write_text("version: [", encoding="utf-8")
    with pytest.raises(RegistryError, match="invalid YAML"):
        Registry.load(broken)


def test_provider_pairing_defaults():
    registry = Registry.from_dict({"version": 1, "providers": {"plain": {"enabled": True}}})
    assert registry.pairing("plain") == ("mmproj-", "mtp-")


# -- bundles ------------------------------------------------------------------------------------

def make_dir(tmp_path, name="models"):
    folder = tmp_path / name
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def test_pairs_projector_and_draft_across_quant_suffixes(tmp_path):
    folder = make_dir(tmp_path)
    gguf(folder / "Qwythos-9B-v2-Q4_K_M.gguf", BASE_METADATA)
    gguf(folder / "mmproj-Qwythos-9B-v2-BF16.gguf", {"clip.has_vision_encoder": True})
    gguf(folder / "mtp-Qwythos-9B-v2.gguf", {"general.architecture": "llama"})

    bundles = discover(folder)

    assert len(bundles) == 1
    bundle = bundles[0]
    assert bundle.kind == BASE and bundle.usable
    assert bundle.projector.name == "mmproj-Qwythos-9B-v2-BF16.gguf"
    assert bundle.draft.name == "mtp-Qwythos-9B-v2.gguf"
    assert bundle.identity
    assert bundle.size_bytes > 0


def test_a_projector_does_not_cross_model_sizes(tmp_path):
    folder = make_dir(tmp_path)
    gguf(folder / "Qwen3.5-2B-Q4.gguf", BASE_METADATA)
    gguf(folder / "Qwen3.5-4B-Q4.gguf", BASE_METADATA)
    gguf(folder / "mmproj-Qwen3.5-4B-BF16.gguf", {"clip.has_vision_encoder": True})

    bundles = {bundle.alias: bundle for bundle in discover(folder)}

    assert bundles["Qwen3.5-4B-Q4"].projector is not None
    assert bundles["Qwen3.5-2B-Q4"].projector is None


def test_imatrix_is_auxiliary_so_the_projector_can_pair(tmp_path):
    folder = make_dir(tmp_path)
    gguf(folder / "KORMo-VL-4B-Q4_K_M.gguf", BASE_METADATA)
    gguf(folder / "KORMo-VL-4B-imatrix.gguf", {"general.architecture": "llama"})
    gguf(folder / "mmproj-KORMo-VL-4B-bf16.gguf", {"clip.has_vision_encoder": True})

    bundles = discover(folder)

    assert len(bundles) == 1
    assert bundles[0].alias == "KORMo-VL-4B-Q4_K_M"
    assert bundles[0].projector is not None
    assert bundles[0].projector.name == "mmproj-KORMo-VL-4B-bf16.gguf"


def test_orphan_projector_is_an_incomplete_bundle(tmp_path):
    folder = make_dir(tmp_path)
    gguf(folder / "mmproj-Qwythos-9B-v2-BF16.gguf", {"clip.has_vision_encoder": True})

    bundles = discover(folder)

    assert len(bundles) == 1
    assert bundles[0].kind == INCOMPLETE
    assert "no matching base" in bundles[0].reason
    assert not bundles[0].usable


def test_orphan_draft_is_an_incomplete_bundle(tmp_path):
    folder = make_dir(tmp_path)
    gguf(folder / "mtp-Lonely-1B.gguf", {"general.architecture": "llama"})
    assert discover(folder)[0].kind == INCOMPLETE


def test_video_understanding_models_are_not_generators(tmp_path):
    folder = make_dir(tmp_path)
    gguf(folder / "SmolVLM2-256M-Video-Instruct-Q4_K_M.gguf", BASE_METADATA)
    gguf(
        folder / "mmproj-SmolVLM2-256M-Video-Instruct-Q8_0.gguf",
        {"general.architecture": "clip", "clip.has_vision_encoder": True},
    )

    bundles = discover(folder)

    assert len(bundles) == 1
    bundle = bundles[0]
    assert bundle.usable
    assert bundle.kind == BASE
    assert bundle.projector is not None
    assert bundle.projector.name.endswith("Q8_0.gguf")


def test_video_generators_are_still_excluded(tmp_path):
    folder = make_dir(tmp_path)
    for name in ("Wan2.2-TI2V-5B.gguf", "CogVideoX-5B.gguf", "Qwen-Image-2.1.gguf"):
        gguf(folder / name, BASE_METADATA)

    bundles = discover(folder)

    assert {bundle.kind for bundle in bundles} == {GENERATOR}


def test_generators_are_excluded(tmp_path):
    folder = make_dir(tmp_path)
    for name in ("qwen-image-2.1.gguf", "Wan2.2-TI2V-5B.gguf", "video-model.gguf"):
        gguf(folder / name, BASE_METADATA)

    bundles = discover(folder)

    assert {bundle.kind for bundle in bundles} == {GENERATOR}
    assert all(not bundle.usable for bundle in bundles)


def test_an_unreadable_base_is_reported_not_hidden(tmp_path):
    folder = make_dir(tmp_path)
    broken = folder / "Broken-Q4.gguf"
    broken.write_bytes(b"not a gguf header at all, definitely not a model file")

    bundles = discover(folder)

    assert bundles[0].kind == UNREADABLE
    assert "bad magic" in bundles[0].reason
    assert not bundles[0].usable


def test_read_headers_false_skips_parsing(tmp_path):
    folder = make_dir(tmp_path)
    (folder / "Opaque-Q4.gguf").write_bytes(b"x" * 64)

    bundles = discover(folder, read_headers=False)

    assert bundles[0].kind == BASE
    assert bundles[0].info is None
    assert bundles[0].usable


def test_summary_counts_kinds(tmp_path):
    folder = make_dir(tmp_path)
    gguf(folder / "Model-Q4.gguf", BASE_METADATA)
    gguf(folder / "mmproj-Orphan.gguf", {})
    gguf(folder / "qwen-image-1.gguf", {})

    overview = summary(discover(folder))

    assert overview["bundles"] == 3
    assert overview["usable"] == 1
    assert overview["by_kind"] == {BASE: 1, INCOMPLETE: 1, GENERATOR: 1}
    assert overview["total_bytes"] > 0


def test_missing_directory_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        discover(tmp_path / "nope")


# -- CLI ----------------------------------------------------------------------------------------

def test_scan_cli_exit_codes(tmp_path):
    from testerd.cli import main

    folder = make_dir(tmp_path)
    gguf(folder / "Model-Q4.gguf", BASE_METADATA)
    assert main(["models", "scan", str(folder)]) == 0

    empty = make_dir(tmp_path, "empty")
    assert main(["models", "scan", str(empty)]) == 1
    assert main(["models", "scan", str(tmp_path / "missing")]) == 2


def test_a_projector_that_rearranges_separators_still_pairs(tmp_path):
    """`MiniCPM-V-4_7-1B` is `MiniCPM-V4.7-1B` to its projector: separators differ in placement."""
    gguf(tmp_path / "MiniCPM-V-4_7-1B-Q4_K_M.gguf", {"general.architecture": "qwen35"})
    gguf(tmp_path / "mmproj-MiniCPM-V4.7-1B-f16-4x.gguf", {"general.architecture": "clip"})

    bundle = discover(tmp_path)[0]

    assert bundle.kind == BASE
    assert bundle.projector is not None


def test_a_projector_with_extra_separators_still_pairs(tmp_path):
    """`mmproj-Ornith-1.5-9B-BF16` names a base called `Ornith1.5-9B-BF16`: separators differ."""
    gguf(tmp_path / "Ornith1.5-9B-BF16.gguf", {"general.architecture": "qwen35"})
    gguf(tmp_path / "mmproj-Ornith-1.5-9B-BF16.gguf", {"general.architecture": "clip"})

    bundle = discover(tmp_path)[0]

    assert bundle.kind == BASE
    assert bundle.projector is not None
    assert bundle.projector.name == "mmproj-Ornith-1.5-9B-BF16.gguf"


def test_a_trailing_mmproj_token_is_a_projector(tmp_path):
    """`Qwen3.5-4B.BF16-mmproj.gguf` names the role after the family, and must pair, not be a base."""
    gguf(tmp_path / "Qwen3.5-4b.gguf", {"general.architecture": "qwen35"})
    gguf(tmp_path / "Qwen3.5-9b.gguf", {"general.architecture": "qwen35"})
    gguf(tmp_path / "Qwen3.5-4B.BF16-mmproj.gguf", {"general.architecture": "clip"})

    bundles = {bundle.alias: bundle for bundle in discover(tmp_path)}

    assert set(bundles) == {"Qwen3.5-4b", "Qwen3.5-9b"}
    assert bundles["Qwen3.5-4b"].projector is not None
    assert bundles["Qwen3.5-4b"].projector.name == "Qwen3.5-4B.BF16-mmproj.gguf"
    assert bundles["Qwen3.5-9b"].projector is None

