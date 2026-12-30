"""Run the analyzers of each profile group: skipped and failed ones become notes"""
from typing import Any, Dict, List, Tuple

from procodewave.i18n import t
from .diffutil import filter_diff


def _describe(error: Exception) -> str:
    return f'{type(error).__name__}: {error}'


def run_analyzers(groups: list, diff: str, all_files: list, context: Dict[str, Any],
                  notes: List[str]) -> Tuple[list, List[str], List[str]]:
    """(profile, files) groups > (findings, used profile names, failed analyzer names)"""
    from procodewave.analyzers import get_analyzer
    from procodewave.analyzers.base import AnalyzerContext, AnalyzerSkipped

    findings: list = []
    used_names: List[str] = []
    failed: List[str] = []
    for prof, files in groups:
        if not files:
            continue
        if prof.name not in used_names:
            used_names.append(prof.name)
        group_diff = diff if len(groups) == 1 else filter_diff(all_files, set(files))
        for name, opts in prof.analyzers:
            try:
                analyzer = get_analyzer(name)
            except Exception as e:  # noqa: BLE001 - broken plugin must not kill the review
                failed.append(name)
                notes.append(t('Analyzer `{name}` failed to load: {error}', name=name, error=_describe(e)))
                continue
            if analyzer is None:
                notes.append(t('Unknown analyzer `{name}`; skipped', name=name))
                continue
            try:
                if not analyzer.applies(prof, files):
                    continue
                ctx = AnalyzerContext(diff_text=group_diff, changed_files=files, options=dict(opts), notes=notes,
                                      **context)
                for finding in analyzer.run(ctx) or []:
                    if not finding.analyzer:
                        finding.analyzer = name
                    findings.append(finding)
            except AnalyzerSkipped as e:
                notes.append(str(e))
            except Exception as e:  # noqa: BLE001 - one analyzer failing must not hide the others
                failed.append(name)
                notes.append(t('Analyzer `{name}` failed: {error}', name=name, error=_describe(e)))
    return findings, used_names, failed
