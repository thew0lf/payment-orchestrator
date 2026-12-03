#!/usr/bin/env python3
"""Generates Python stubs for the risk contract into src/risk_scoring/gen. Run after any contract change."""
import pathlib
import sys

import grpc_tools
from grpc_tools import protoc

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2].parent / "contracts" / "proto"
OUT = HERE.parent / "src" / "risk_scoring" / "gen"
OUT.mkdir(parents=True, exist_ok=True)
WKT = pathlib.Path(grpc_tools.__file__).parent / "_proto"
files = ["payorch/common/v1/common.proto", "payorch/risk/v1/risk.proto"]
rc = protoc.main(["protoc", f"-I{ROOT}", f"-I{WKT}", f"--python_out={OUT}", f"--pyi_out={OUT}", f"--grpc_python_out={OUT}", *files])
if rc:
    sys.exit(rc)
for d in OUT.rglob("*"):
    if d.is_dir() and not (d / "__init__.py").exists():
        (d / "__init__.py").write_text("")
print(f"generated into {OUT}")
