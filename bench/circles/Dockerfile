FROM programbench/jgm_1776_pandoc.5caad90@sha256:02add2de637e9b5f42ecb3600944a15f7a6311107a872f2a95b31eb97c279681
WORKDIR /tmp
RUN python3 -m pip install --no-cache-dir --only-binary=:all: --no-deps numpy==1.26.4 scipy==1.15.3
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
WORKDIR /workspace
