"""Read and verify the release identity without importing runtime code."""
import ast
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def release_version(root=ROOT):
    root = Path(root)
    tree = ast.parse((root / "src/gfl2_packet_csv/__init__.py").read_text(encoding="utf-8"))
    declarations = [node.value for node in tree.body if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Name) and target.id == "__version__" for target in node.targets)]
    if len(declarations) != 1 or not isinstance(declarations[0], ast.Constant):
        raise ValueError("Release version must be one literal declaration")
    version = declarations[0].value
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-RC[1-9][0-9]*)?", version):
        raise ValueError("Unsupported release version")
    metadata = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    if metadata["project"]["version"] != version:
        raise ValueError("Release version mismatch: pyproject.toml")
    batch = (root / "start_packet_csv_exporter.bat").read_text(encoding="utf-8")
    if re.findall(r'^set "APP_VERSION=([^"\r\n]+)"\s*$', batch, re.M | re.I) != [version]:
        raise ValueError("Release version mismatch: startup script")
    return version


if __name__ == "__main__":
    print(release_version())
