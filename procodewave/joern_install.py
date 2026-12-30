"""Joern for the shared engine installer; the command of setup.sh, setup.ps1 and the Action."""

import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Optional

from procodewave.engines import installer

# Last version tested by us, used when no newer release can be used
JOERN_VERSION = "v4.0.722"
# SHA-512 of each archive of that release (change together with JOERN_VERSION)
_SHA512 = {
    "linux-x86_64": "7fa1b477fa3b51fbf884be56b6fc3b822c3d2c529c701e07107b7177c8add22f4356da12bdd8ec38949daea228ac01db5b76542933a37ab318e88f4cd15a590a",
    "linux-arm64": "a2df7d19a455f0153eb3ea9eb03ec6d3a6d1c3c462d2b5301073d2d63217344abed2643fee856fa17200e9e64370a09c063bf0d82db184aeb40338d92fe577a7",
    "macos-x86_64": "9ca3ed3196cab8e076e9c62c202649921e5b25a2e6ff136d1674da436927a40f84f59ee459ca11e8069b3b03cbeb52260d813c7050c8cd5e8a644568310aa8f8",
    "macos-arm64": "b89e6897f4374107bee6e991cd170920066800c42920df492bdaee1ceddb23dac54440f5ea4a5d926ce84625658977af07062c4e494fbc39cc6cec567ae95f7c",
    "windows-x86_64": "5b064f410149f0bdd25c682e42e833ceeda950d8b86bea753ec941a6237c7ea7c115047fca1bc2800c7adec509c6eacd4b3c5588b6a6d495235106c0e961c831",
    "windows-arm64": "e4350786ce6a08682fe96dcfb5a1a1f22b840e904c267d188ec94328888499cb352ddf4622c49584137c9d5ada36a2183fe3c68293e87807da4f45af5ea9af7a",
}
# language > {file: content}; in each, order() has to be found calling total()
_SAMPLES = {
    "java": {"demo/Service.java": "package demo;\npublic class Service { public int total(int a) { return a * 2; } }\n",
             "demo/Controller.java": "package demo;\npublic class Controller { int order() { return new Service().total(1); } }\n"},
    "python": {"app/service.py": "def total(a):\n    return a * 2\n",
               "app/view.py": "from app.service import total\n\ndef order():\n    return total(1)\n"},
}


def _use_system_readlink(folder: Path) -> None:
    """Joern's launchers call GNU greadlink on macOS, which needs coreutils; macOS readlink -f does the same."""
    if sys.platform != "darwin":
        return
    for script in folder.iterdir():
        if script.is_file():
            content = script.read_bytes()
            if b"greadlink -f" in content:
                script.write_bytes(content.replace(b"greadlink -f", b"readlink -f"))


def _has_java() -> bool:
    from procodewave.joern_indexer import resolve_java_home
    return bool(resolve_java_home() or shutil.which("java"))


def check_sample(launcher: Path) -> Optional[str]:
    """Trace a few lines of Java and Python with this Joern > None, or what was not found"""
    from procodewave.engines import joern
    previous = os.environ.get("PROCODEWAVE_JOERN_BIN")
    os.environ["PROCODEWAVE_JOERN_BIN"] = str(launcher)
    try:
        for language, files in _SAMPLES.items():
            with tempfile.TemporaryDirectory() as root:
                for name, content in files.items():
                    path = Path(root) / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(content, encoding="utf-8")
                graph = joern.build_call_graph(Path(root), language)
            names = {key: function.name for key, function in graph.functions.items()}
            if not any(names.get(c.caller) == "order" and names.get(c.callee) == "total" for c in graph.calls):
                return "; ".join(graph.not_checked) or f"the {language} call was not found"
        return None
    finally:
        if previous is None:
            os.environ.pop("PROCODEWAVE_JOERN_BIN", None)
        else:
            os.environ["PROCODEWAVE_JOERN_BIN"] = previous


SPEC = installer.EngineSpec(
    name="Joern", repository="joernio/joern", folder="joern-cli", launcher="joern", words=("joern", "cli"),
    pinned_version=JOERN_VERSION, pinned_asset="joern-cli-{platform}.zip", pinned_sha512=_SHA512,
    can_check=_has_java, check=check_sample, prepare=_use_system_readlink)


def installed_version(joern_folder: Path) -> str:
    """Version the installer put there, the tested one when unknown"""
    return installer.read_state(joern_folder.parent, SPEC).get("version") or JOERN_VERSION


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Install Joern from its GitHub releases")
    parser.add_argument("--dest", help="folder that receives joern-cli")
    parser.add_argument("--url", default="", help="another joern-cli zip (a mirror); not checksum-verified")
    parser.add_argument("--print-candidate", action="store_true", help="print the version that would be tried first")
    args = parser.parse_args(argv)
    try:
        if args.print_candidate:
            print(installer.candidates_to_try(SPEC, [])[0].version)
            return 0
        if not args.dest:
            parser.error("--dest is required")
        launcher = installer.install(SPEC, Path(args.dest), args.url)
        print(f"[+] Joern {installed_version(launcher.parent)}: {launcher}")
    except (installer.InstallError, OSError) as error:
        print(f"[!] Joern was not installed: {error}", file=sys.stderr)
        return getattr(error, "exit_code", installer.EXIT_FAILED)
    return 0


if __name__ == "__main__":
    sys.exit(main())
