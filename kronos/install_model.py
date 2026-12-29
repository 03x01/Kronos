"""Explicit one-time install of the supported ONNX model. Never run automatically."""

import argparse
import hashlib
import os
import shutil
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

URL = "https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz"
EXPECTED = "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3"


def install(package, directory):
    if directory.exists():
        raise FileExistsError(directory)
    directory.parent.mkdir(parents=True, exist_ok=True)
    with package.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != EXPECTED:
            raise ValueError("Unexpected archive checksum")
        source.seek(0)
        with TemporaryDirectory(dir=directory.parent) as work:
            staging = Path(work) / "weights"
            staging.mkdir()
            with tarfile.open(fileobj=source, mode="r:gz") as archive:
                for name in ("model.onnx", "tokenizer.json"):
                    member = archive.getmember("onnx/" + name)
                    if not member.isfile():
                        raise ValueError("Invalid model file")
                    with (
                        archive.extractfile(member) as data,
                        (staging / name).open("xb") as out,
                    ):
                        shutil.copyfileobj(data, out)
            os.rename(staging, directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    if args.archive:
        install(args.archive, args.directory)
    else:
        with TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "model.tar.gz"
            with urlopen(URL, timeout=90) as response, bundle.open("xb") as output:
                shutil.copyfileobj(response, output)
            install(bundle, args.directory)
    print("Installed verified model in", args.directory)
