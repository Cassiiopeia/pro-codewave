"""A numbered function body that fits a line limit"""
from typing import Iterable, List, Sequence, Tuple

_MAXIMUM_SIGNATURE_LINES = 6
_FOCUS_RADII = (15, 8, 3, 0)  # lines kept around each line of interest, widest that fits


def excerpt(lines: Sequence[str], first: int, focus: Iterable[int], limit: int) -> Tuple[str, bool]:
    """Numbered source. Over `limit`: signature and lines of interest stay, omitted ranges are named"""
    total = len(lines)
    keep = set(range(total))
    if total > limit:
        signature = 1
        while signature < min(total, _MAXIMUM_SIGNATURE_LINES) and not lines[signature - 1].rstrip().endswith(('{', ':')):
            signature += 1
        wanted = [n - first for n in focus if first <= n < first + total]
        for radius in _FOCUS_RADII:
            keep = set(range(signature))
            for index in wanted:
                keep.update(range(max(0, index - radius), min(total, index + radius + 1)))
            if len(keep) <= limit:
                break
        if not wanted:
            keep = set(range(limit))
        keep = set(sorted(keep)[:limit])
    shown: List[str] = []
    gap = 0
    for index in range(total + 1):
        if index < total and index not in keep:
            gap += 1
            continue
        if gap:
            shown.append(f'      ... lines {first + index - gap}-{first + index - 1} omitted')
            gap = 0
        if index < total:
            shown.append(f'{first + index:5} {lines[index]}')
    return '\n'.join(shown), total > len(keep)
