# llama.cpp CUDA + CPU servers for the Pocket OS run box.
# Build stage: nvidia/cuda 12.8.1 devel, Ubuntu 24.04, linux/amd64 digest.
# Final stage: Ubuntu 24.04 with only the two llama-server binaries and the
# CUDA runtime libraries. The host supplies libcuda.so.1.

FROM nvidia/cuda:12.8.1-devel-ubuntu24.04@sha256:4b9ed5fa8361736996499f64ecebf25d4ec37ff56e4d11323ccde10aa36e0c43 AS llama-build

ARG LLAMA_COMMIT=7b923e60af99239b876f33c192b736623ab573cf
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        cmake \
        build-essential \
        wget \
        libc-bin \
        git \
        pkg-config \
        libssl-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
RUN wget -q -O /tmp/llama.cpp.tar.gz \
        "https://github.com/ggml-org/llama.cpp/archive/${LLAMA_COMMIT}.tar.gz" \
    && tar -xzf /tmp/llama.cpp.tar.gz -C /src \
    && mv "/src/llama.cpp-${LLAMA_COMMIT}" /src/llama.cpp \
    && rm -f /tmp/llama.cpp.tar.gz

# CUDA server. Three architectures: sm_86, sm_89, sm_120. NCCL is off:
# this project uses one GPU.
RUN cmake -S /src/llama.cpp -B /src/build-cuda \
        -DGGML_CUDA=ON \
        -DGGML_CUDA_NCCL=OFF \
        -DCMAKE_CUDA_ARCHITECTURES="86;89;120" \
        -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_SHARED_LIBS=OFF \
        -DLLAMA_BUILD_TESTS=OFF \
        -DLLAMA_BUILD_EXAMPLES=OFF \
    && cmake --build /src/build-cuda --target llama-server -j"$(nproc)" \
    && test -x /src/build-cuda/bin/llama-server \
    && ldd /src/build-cuda/bin/llama-server | tee /tmp/cuda-llama-ldd.txt \
    && if grep 'not found' /tmp/cuda-llama-ldd.txt | grep -v 'libcuda.so.1'; then \
         echo "CUDA llama-server has unresolved libraries other than libcuda.so.1"; \
         exit 1; \
       fi

# CPU server from the same commit. GitHub Check 11 uses this because the
# runner has no GPU and no NVIDIA driver.
RUN cmake -S /src/llama.cpp -B /src/build-cpu \
        -DGGML_CUDA=OFF \
        -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_SHARED_LIBS=OFF \
        -DLLAMA_BUILD_TESTS=OFF \
        -DLLAMA_BUILD_EXAMPLES=OFF \
    && cmake --build /src/build-cpu --target llama-server -j"$(nproc)" \
    && test -x /src/build-cpu/bin/llama-server

# Copy each CUDA runtime library once, then recreate the .so symlink names.
# Do not copy nvcc, headers, or libcuda.so.1.
RUN mkdir -p /opt/llama-cuda-libs \
    && CUDA_LIB="" \
    && for candidate in /usr/local/cuda/lib64 /usr/local/cuda/targets/x86_64-linux/lib; do \
         if [ -d "$candidate" ]; then CUDA_LIB="$candidate"; break; fi; \
       done \
    && test -n "$CUDA_LIB" \
    && for pat in libcudart.so libcublas.so libcublasLt.so libnvJitLink.so libnvrtc.so libnvrtc-builtins.so libnvfatbin.so libnvvm.so; do \
         found=0; \
         for f in "$CUDA_LIB"/${pat}*; do \
           if [ -e "$f" ]; then \
             found=1; \
             real="$(readlink -f "$f")"; \
             realbase="$(basename "$real")"; \
             name="$(basename "$f")"; \
             if [ ! -e "/opt/llama-cuda-libs/$realbase" ]; then \
               cp -a "$real" "/opt/llama-cuda-libs/$realbase"; \
             fi; \
             if [ "$name" != "$realbase" ]; then \
               ln -sfn "$realbase" "/opt/llama-cuda-libs/$name"; \
             fi; \
           fi; \
         done; \
         if [ "$pat" = "libcudart.so" ] || [ "$pat" = "libcublas.so" ] || [ "$pat" = "libcublasLt.so" ]; then \
           test "$found" -eq 1; \
         fi; \
       done \
    && ls -l /opt/llama-cuda-libs

FROM ubuntu:24.04@sha256:2cdbdced2e493da98397988c0b9d4da21e8d4e4294a9bda51ee17d2df95e246a

LABEL org.opencontainers.image.source="https://github.com/goatypixel821-hash/qwen-test"
LABEL org.opencontainers.image.description="llama.cpp v1.2.0 CUDA and CPU llama-server plus CUDA runtime libraries. No CUDA compiler."

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libc-bin \
        libgomp1 \
        libcurl4 \
        libssl3t64 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=llama-build /src/build-cuda/bin/llama-server /usr/local/bin/llama-server
COPY --from=llama-build /src/build-cpu/bin/llama-server /usr/local/bin/llama-server-cpu
COPY --from=llama-build /opt/llama-cuda-libs/ /usr/local/lib/llama-cuda/
RUN echo /usr/local/lib/llama-cuda > /etc/ld.so.conf.d/llama-cuda.conf \
    && ldconfig \
    && test -x /usr/local/bin/llama-server \
    && test -x /usr/local/bin/llama-server-cpu \
    && (/usr/local/bin/llama-server-cpu --help >/tmp/llama-server-cpu-help.txt 2>&1 || true) \
    && grep -q -- "--load-mode" /tmp/llama-server-cpu-help.txt \
    && grep -q -- "--cpu-moe" /tmp/llama-server-cpu-help.txt \
    && rm -f /tmp/llama-server-cpu-help.txt
