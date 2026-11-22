"""Bundle discovery and pairing (FR-12.x, §9.2).

A flat folder is not a model list. The rules turn it into one:

* a `.gguf` is a **base** unless its name carries a role prefix or a generator marker;
* `mmproj-<base>*.gguf` pairs with its base, and an unpaired projector is an **incomplete bundle**
  — the exact failure the registry notes record (`mmproj-Qwythos-9B-v2-BF16.gguf` with no base);
* `mtp-<base>*.gguf` is a draft head for speculative decoding;
* `*image*`, `*TI2V*`, `*video*` are **generators**, not testers.

Identity is the base's header hash plus its file size, which is why discovery reads headers and does
not open weights.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .gguf import GgufError, GgufInfo, read_gguf_header

PROJECTOR_PREFIX = "mmproj-"
DRAFT_PREFIX = "mtp-"
GENERATOR_MARKERS = ("image", "ti2v", "video")
# "video" alone is not a generator signal: `SmolVLM2-…-Video-Instruct` reads video frames, it does not
# produce them. Names that say instruct/chat/vlm are understanding models whatever their modality.
UNDERSTANDING_MARKERS = ("instruct", "chat", "vlm", "vision")

BASE = "base"
INCOMPLETE = "incomplete_bundle"
GENERATOR = "unusable_generator"
UNREADABLE = "unreadable"


@dataclass(frozen=True)
class Bundle:
    alias: str
    kind: str
    base: Path | None = None
    projector: Path | None = None
    draft: Path | None = None
    info: GgufInfo | None = None
    reason: str = ""

    @property
    def usable(self) -> bool:
        return self.kind == BASE

    @property
    def identity(self) -> str:
        return self.info.header_hash if self.info else ""

    @property
    def size_bytes(self) -> int:
        total = 0
        for path in (self.base, self.projector, self.draft):
            if path is not None and path.exists():
                total += path.stat().st_size
        return total

    def as_dict(self) -> dict:
        return {
            "alias": self.alias,
            "kind": self.kind,
            "usable": self.usable,
            "reason": self.reason,
            "base": self.base.name if self.base else None,
            "projector": self.projector.name if self.projector else None,
            "draft": self.draft.name if self.draft else None,
            "identity": self.identity,
            "size_bytes": self.size_bytes,
            "info": self.info.as_dict() if self.info else None,
        }


AUXILIARY_MARKERS = ("imatrix",)


def _role(path: Path, projector_prefix: str, draft_prefix: str, generator_markers) -> str:
    stem = path.stem.lower()
    name = path.name.lower()
    # An imatrix is calibration data with a .gguf extension, not a model: treating it as a base made
    # KORMo's projector "ambiguous" and left the VLM without vision.
    if any(marker in stem for marker in AUXILIARY_MARKERS):
        return "auxiliary"
    # `mmproj-Qwythos…` and `Qwen3.5-4B.BF16-mmproj` are both projectors: the role token can sit at
    # either end of a name, and treating the second as a base makes it a model that cannot load.
    if stem.startswith(projector_prefix.lower()) or "mmproj" in re.split(r"[-_.]", stem):
        return "projector"
    if stem.startswith(draft_prefix.lower()):
        return "draft"
    if any(marker in name for marker in generator_markers) and not any(
        marker in name for marker in UNDERSTANDING_MARKERS
    ):
        return "generator"
    return "base"


def _rest(path: Path, prefix: str) -> str:
    """The part of the stem that names the family, without the role token.

    The token may lead (`mmproj-Qwythos-9B`) or trail (`Qwen3.5-4B.BF16-mmproj`); both must reduce to
    the family name before matching, or a trailing-token projector pairs with nothing.
    """
    stem = path.stem
    if stem.lower().startswith(prefix.lower()):
        return stem[len(prefix) :]
    token = prefix.strip("-_.")
    return re.sub(rf"[-_.]?{re.escape(token)}[-_.]?", "", stem, flags=re.IGNORECASE)


def _tokens(text: str) -> list[str]:
    return [part for part in re.split(r"[-_.]", text.lower()) if part]


_SIZE_TOKEN = re.compile(r"^\d+(?:\.\d+)?b?$")


def _next_token(text: str, start: int) -> str | None:
    parts = [part for part in re.split(r"[-_.]", text[start:]) if part]
    return parts[0] if parts else None


def _match_base(rest: str, bases: list[Path]) -> tuple[Path | None, str]:
    """Pair a role file with its base by the longest token-boundary common prefix.

    Strict stem prefixes are not enough: `mmproj-Qwythos-9B-v2-BF16` extends a base named
    `Qwythos-9B-v2-Q4_K_M`, where neither stem is a prefix of the other. Token-boundary matching
    handles that, and two guards keep it honest:

    * a shared prefix whose *next* tokens are both sizes and differ (`2b` vs `4b`) is not a family
      match — a projector for the 4B model must not attach to the 2B one;
    * a tie between two bases is reported as ambiguous instead of guessed.
    """
    rest_lower = rest.lower()
    for candidate in bases:
        if candidate.stem.lower() == rest_lower:
            return candidate, "exact"

    def _normalised(text: str) -> str:
        return re.sub(r"[-_.]", "", text.lower())

    # Separators are not always consistent: `mmproj-Ornith-1.5-9B` names a base called
    # `Ornith1.5-9B`. Compare with separators removed before giving up.
    normalised_rest = _normalised(rest)
    for candidate in bases:
        if _normalised(candidate.stem) == normalised_rest:
            return candidate, "exact"

    scored: list[tuple[int, Path]] = []
    for candidate in bases:
        stem = candidate.stem.lower()
        common = 0
        for left, right in zip(rest_lower, stem):
            if left != right:
                break
            common += 1
        if common == 0:
            continue
        # Trim to the last separator so a shared `qwen3.5-` does not pair two different sizes.
        trimmed = max(
            rest_lower.rfind("-", 0, common),
            rest_lower.rfind("_", 0, common),
            rest_lower.rfind(".", 0, common),
        )
        if trimmed > 0:
            common = trimmed
        if len(_tokens(rest_lower[:common])) < 2:
            continue

        rest_next = _next_token(rest_lower, common)
        base_next = _next_token(stem, common)
        if (
            rest_next
            and base_next
            and rest_next != base_next
            and _SIZE_TOKEN.match(rest_next)
            and _SIZE_TOKEN.match(base_next)
        ):
            continue

        scored.append((common, candidate))

    if not scored:
        # Last resort: separators can differ in *placement*, not just presence — `MiniCPM-V-4_7-1B`
        # is named `MiniCPM-V4.7-1B` by its projector. Compare with separators removed and require a
        # long shared prefix, so two different models never collide (`qwen3.5-2b` vs `-9b` shares 6).
        for candidate in bases:
            left = _normalised(rest)
            right = _normalised(candidate.stem)
            common = 0
            for a, b in zip(left, right):
                if a != b:
                    break
                common += 1
            if common < 12:
                continue
            if left[common - 1].isdigit() and left[common : common + 1].isdigit():
                continue  # a different size: 2b vs 9b
            scored.append((common, candidate))

    if not scored:
        return None, "no matching base"

    scored.sort(key=lambda item: (-item[0], item[1].stem.lower()))
    best_length, best = scored[0]
    if len(scored) > 1 and scored[1][0] == best_length:
        return None, f"ambiguous base ({best.stem} or {scored[1][1].stem})"
    return best, "prefix"


def discover(
    directory: str | Path,
    *,
    projector_prefix: str = PROJECTOR_PREFIX,
    draft_prefix: str = DRAFT_PREFIX,
    generator_markers: tuple[str, ...] = GENERATOR_MARKERS,
    read_headers: bool = True,
) -> list[Bundle]:
    folder = Path(directory)
    if not folder.is_dir():
        raise FileNotFoundError(f"not a directory: {folder}")

    roles: dict[str, list[Path]] = {
        "base": [], "projector": [], "draft": [], "generator": [], "auxiliary": []
    }
    for path in sorted(folder.glob("*.gguf")):
        roles[_role(path, projector_prefix, draft_prefix, generator_markers)].append(path)

    bases = roles["base"]
    projector_for: dict[Path, Path] = {}
    draft_for: dict[Path, Path] = {}
    orphans: list[Bundle] = []

    for path in roles["projector"]:
        base, why = _match_base(_rest(path, projector_prefix), bases)
        if base is None:
            orphans.append(
                Bundle(
                    alias=path.stem,
                    kind=INCOMPLETE,
                    projector=path,
                    reason=f"{why} for projector {path.name}",
                )
            )
        else:
            projector_for[base] = path

    for path in roles["draft"]:
        base, why = _match_base(_rest(path, draft_prefix), bases)
        if base is None:
            orphans.append(
                Bundle(
                    alias=path.stem,
                    kind=INCOMPLETE,
                    draft=path,
                    reason=f"{why} for draft head {path.name}",
                )
            )
        else:
            draft_for[base] = path

    bundles: list[Bundle] = []
    for base in bases:
        info: GgufInfo | None = None
        reason = ""
        kind = BASE
        if read_headers:
            try:
                info = read_gguf_header(base)
            except (GgufError, OSError) as exc:
                kind = UNREADABLE
                reason = str(exc)
        bundles.append(
            Bundle(
                alias=base.stem,
                kind=kind,
                base=base,
                projector=projector_for.get(base),
                draft=draft_for.get(base),
                info=info,
                reason=reason,
            )
        )

    for path in roles["generator"]:
        bundles.append(
            Bundle(alias=path.stem, kind=GENERATOR, base=path, reason="generator, not a tester")
        )

    bundles.extend(orphans)
    bundles.sort(key=lambda bundle: bundle.alias.lower())
    return bundles


def summary(bundles: list[Bundle]) -> dict:
    counts: dict[str, int] = {}
    for bundle in bundles:
        counts[bundle.kind] = counts.get(bundle.kind, 0) + 1
    return {
        "bundles": len(bundles),
        "usable": sum(1 for bundle in bundles if bundle.usable),
        "by_kind": counts,
        "total_bytes": sum(bundle.size_bytes for bundle in bundles),
    }

