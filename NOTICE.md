# Third-party software in Ailurus Memory

Ailurus Memory itself is under the GNU General Public License, version 3 or later
([LICENSE](LICENSE)). The parts below are not; each keeps its own licence. The downloads and
the container image contain them unmodified. Which of them a download contains depends on the
platform. The exact versions in the container image are in
[docker/requirements.lock](docker/requirements.lock).

## Python and its packages

| Software | Licence |
|---|---|
| [Python](https://www.python.org) | PSF License |
| mcp, mcp-types, anyio, attrs, annotated-types, h11, jsonschema, jsonschema-specifications, referencing, rpds-py, pydantic, pydantic-core, PyJWT, typing-inspection, truststore, platformdirs, keyring, jaraco.classes, jaraco.context, jaraco.functools, more-itertools, jeepney, filelock, PyYAML, PyObjC | MIT |
| cffi | MIT-0 |
| starlette, uvicorn, sse-starlette, httpx2, httpcore2, idna, click, itsdangerous, pycparser, SecretStorage, fsspec, protobuf, pywin32-ctypes | BSD-3-Clause |
| cryptography | Apache-2.0 or BSD-3-Clause |
| packaging | Apache-2.0 or BSD-2-Clause |
| python-multipart, opentelemetry-api, tzdata, huggingface-hub, hf-xet, tokenizers, flatbuffers | Apache-2.0 |
| typing-extensions | PSF-2.0 |
| tqdm | MPL-2.0 and MIT |
| onnxruntime | MIT |
| numpy | BSD-3-Clause, with parts under 0BSD, MIT and CC0-1.0 |
| Pillow | MIT-CMU |
| [pystray](https://github.com/moses-palmer/pystray) | LGPL-3.0 |

The source of every package is on [PyPI](https://pypi.org) under its name.

## PyInstaller

The Windows, macOS and portable Linux downloads are packed with
[PyInstaller](https://pyinstaller.org) and contain its bootloader. GNU GPL version 2 or later,
with an exception that allows programs under any licence to be packed with it.

## Sparkle

Automatic updates on macOS. `Sparkle.framework`, unmodified, from
https://github.com/sparkle-project/Sparkle/releases. Copyright (c) 2006-2013 Andy Matuschak
and the Sparkle contributors. MIT.

## The search model

`paraphrase-multilingual-MiniLM-L12-v2` by Nils Reimers and Iryna Gurevych
(sentence-transformers, UKP Lab), from https://huggingface.co/sentence-transformers. Apache
License 2.0. The container image includes the ONNX export and the tokenizer; elsewhere the
program downloads them when search by meaning is switched on.
