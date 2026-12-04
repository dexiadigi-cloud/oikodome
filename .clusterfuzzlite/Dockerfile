# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
# OSS-Fuzz Python builder: Python 3.11.13, Atheris 3.0.0 and PyInstaller 6.10.0 at this digest.
FROM gcr.io/oss-fuzz-base/base-builder-python@sha256:496810e9b6b45ac80906a2af3dba161307fb28ad068d4026fd00a827882a4a32
COPY .clusterfuzzlite/requirements.txt /tmp/fuzz-requirements.txt
RUN python3 -m pip install --no-cache-dir --no-deps --only-binary=:all: --require-hashes \
    -r /tmp/fuzz-requirements.txt
COPY . $SRC/blender-plugin
WORKDIR $SRC/blender-plugin
COPY .clusterfuzzlite/build.sh $SRC/
