"""Install pinned local inference artifacts; no system/driver changes.
Run from the-lab-io. All artifacts stay under data/local-inference, outside project quotas.
"""

import argparse
import concurrent.futures
import hashlib
import json
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

import httpx

ROOT = Path("data/local-inference").resolve()
MODELS = [
    (
        "gemma4-31b",
        "ggml-org/gemma-4-31B-it-GGUF",
        "3d47a7e680fb9526dcac74335858f0f31acc9c27",
        "gemma-4-31B-it-Q4_0.gguf",
        17992313088,
        "031dc1c5fa9c5a0abbf3c39c5173fb2af65f5ac2dc2a090268561d3c72dcd834",
    ),
    (
        "qwen3.8-27b",
        "unsloth/Qwen3.8-27B-GGUF",
        "4ca720788d1e01f1bff70c033e0d0028fd02e502",
        "Qwen3.8-27B-UD-Q4_K_M.gguf",
        16464440224,
        "322e194ff79741c7baa497c240f677f54b201b0efab44ca8e50f122b39123482",
    ),
    (
        "qwen3-coder",
        "unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF",
        "b17cb02dd882d5b6ab62fc777ad2995f19668350",
        "Qwen3-Coder-30B-A3B-Instruct-Q4_K_M.gguf",
        18556689568,
        "fadc3e5f8d42bf7e894a785b05082e47daee4df26680389817e2093056f088ad",
    ),
]


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch(url, path, sha, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size == size and digest(path) == sha:
        print("Already verified:", path.name, flush=True)
        return path
    temp = path.with_suffix(path.suffix + ".part")
    print("Downloading:", path.name, f"{size / 1e9:.2f} GB", flush=True)
    if size > 1_000_000_000:
        fetch_ranges(url, temp, size)
    else:
        subprocess.run(
            [
                "curl",
                "--fail",
                "--location",
                "--silent",
                "--show-error",
                "--retry",
                "3",
                "--connect-timeout",
                "30",
                "--continue-at",
                "-",
                "--output",
                str(temp),
                url,
            ],
            check=True,
        )
    if temp.stat().st_size != size or digest(temp) != sha:
        raise RuntimeError(f"Checksum/size mismatch: {temp}; not installed")
    temp.replace(path)
    print("SHA256 verified:", path.name, flush=True)
    return path


def fetch_ranges(url, temp, size):
    start = temp.stat().st_size if temp.exists() else 0
    chunks = temp.with_suffix(".chunks")
    chunks.mkdir(exist_ok=True)
    step = 64 * 1024 * 1024
    spans = [(a, min(a + step, size) - 1) for a in range(start, size, step)]
    with httpx.Client(timeout=120, follow_redirects=True) as client:

        def one(span):
            lo, hi = span
            target = chunks / f"{lo}-{hi}.chunk"
            if target.exists() and target.stat().st_size == hi - lo + 1:
                return target
            partial = target.with_suffix(".working")
            for attempt in range(4):
                try:
                    with client.stream("GET", url, headers={"Range": f"bytes={lo}-{hi}"}) as response:
                        response.raise_for_status()
                        if (
                            response.status_code != 206
                            or response.headers.get("content-range") != f"bytes {lo}-{hi}/{size}"
                        ):
                            raise RuntimeError("Server did not honor the requested range")
                        with partial.open("wb") as out:
                            for data in response.iter_bytes(1024 * 1024):
                                out.write(data)
                    if partial.stat().st_size != hi - lo + 1:
                        raise RuntimeError("Incomplete download range")
                    partial.replace(target)
                    return target
                except (httpx.HTTPError, RuntimeError):
                    if attempt == 3:
                        raise
                    time.sleep(2**attempt)

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(one, spans))
    with temp.open("ab") as out:
        for lo, hi in spans:
            with (chunks / f"{lo}-{hi}.chunk").open("rb") as source:
                shutil.copyfileobj(source, out)
    shutil.rmtree(chunks)


def model(item):
    alias, repo, rev, filename, size, sha = item
    path = fetch(
        f"https://huggingface.co/{repo}/resolve/{rev}/{filename}?download=true",
        ROOT / "models" / filename,
        sha,
        size,
    )
    return {
        "id": alias,
        "path": str(path),
        "repository": repo,
        "revision": rev,
        "sha256": sha,
        "size": size,
        "verified_at": time.time(),
    }


def engine():
    if (ROOT / "engine.json").exists():
        return json.loads((ROOT / "engine.json").read_text())
    if (ROOT / "installed.json").exists():
        installed = json.loads((ROOT / "installed.json").read_text())
        existing = installed.get("engine", {})
        if Path(existing.get("binary", "")).is_file():
            return existing
    with httpx.Client(timeout=45, follow_redirects=True) as c:
        release = (
            c.get("https://api.github.com/repos/ggml-org/llama.cpp/releases/latest")
            .raise_for_status()
            .json()
        )
        pointer = next((a for a in release["assets"] if a["name"] == "nightly-tag.txt"), None)
        if pointer:
            tag = c.get(pointer["browser_download_url"]).raise_for_status().text.strip()
            release = (
                c.get("https://api.github.com/repos/ggml-org/llama.cpp/releases/tags/" + tag)
                .raise_for_status()
                .json()
            )
    assets = [
        a
        for a in release["assets"]
        if "ubuntu-cuda-12.8-x64" in a["name"] and a["name"].endswith(".tar.gz")
    ]
    if not assets:
        raise RuntimeError(
            "No CUDA 12.8 x64 release assets. Inspect release before choosing a different build."
        )
    directory = ROOT / "engine" / release["tag_name"]
    directory.mkdir(parents=True, exist_ok=True)
    for a in assets:
        checksum = a.get("digest", "").removeprefix("sha256:")
        if len(checksum) != 64:
            raise RuntimeError("Release asset has no published SHA256")
        archive = fetch(a["browser_download_url"], ROOT / "downloads" / a["name"], checksum, a["size"])
        with tarfile.open(archive) as tf:
            tf.extractall(directory, filter="data")
    binaries = list(directory.rglob("llama-server"))
    if len(binaries) != 1:
        raise RuntimeError(f"Expected one llama-server, found {binaries}")
    return {
        "binary": str(binaries[0]),
        "release": release["tag_name"],
        "assets": [a["name"] for a in assets],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", action="append", choices=[m[0] for m in MODELS],
                        help="Install only these models, preserving other installed models")
    args = parser.parse_args()
    selected = [m for m in MODELS if not args.model or m[0] in args.model]
    ROOT.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        tasks = [pool.submit(model, item) for item in selected]
        binary = pool.submit(engine)
        pending = [*tasks, binary]
        while pending:
            _, pending = concurrent.futures.wait(pending, timeout=30)
            if pending:
                print(
                    "Downloaded GB:",
                    round(
                        sum(p.stat().st_size for p in (ROOT / "models").rglob("*") if p.is_file()) / 1e9,
                        2,
                    ),
                    flush=True,
                )
        manifest = ROOT / "installed.json"
        previous = json.loads(manifest.read_text()) if manifest.exists() else {"models": []}
        models = {m["id"]: m for m in previous["models"]}
        models.update({m["id"]: m for m in (t.result() for t in tasks)})
        installed = {"engine": binary.result(), "models": list(models.values())}
    temp = ROOT / "installed.json.tmp"
    temp.write_text(json.dumps(installed, indent=2))
    temp.replace(ROOT / "installed.json")
    print("Installed:", json.dumps(installed, indent=2), flush=True)


if __name__ == "__main__":
    main()
