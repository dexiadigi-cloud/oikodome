# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
# OSS-Fuzz Python builder: Python 3.11.13, Atheris 3.0.0 and PyInstaller 6.10.0 at this digest.
FROM gcr.io/oss-fuzz-base/base-builder-python@sha256:9916fa3d1ec93eec1b84decf5532027126e7c43db0d983d4d46bd84e323e4f79
COPY .clusterfuzzlite/requirements.txt /tmp/fuzz-requirements.txt
RUN python3 -m pip install --no-cache-dir --no-deps --only-binary=:all: --require-hashes \
    -r /tmp/fuzz-requirements.txt
COPY . $SRC/blender-plugin
WORKDIR $SRC/blender-plugin
COPY .clusterfuzzlite/build.sh $SRC/
