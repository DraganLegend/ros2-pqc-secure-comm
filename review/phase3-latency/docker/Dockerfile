# 量測映像，amd64 與 arm64 共用。與根目錄 Dockerfile 的差異：固定 base digest、liboqs 與 liboqs-python 的
# commit，且不含遞迴刪除。digest 是多架構索引，Docker 會自動選用與主機相同的架構。
FROM ros:humble-ros-base-jammy@sha256:c9216ad36f6d7c69994cb192df28f6d325766dc2e0851f0c2809f438d7e5c221
SHELL ["/bin/bash", "-c"]
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential cmake ninja-build git python3-pip python3-colcon-common-extensions python3-numpy \
    python3-pytest python3-yaml libssl-dev
WORKDIR /opt
RUN git clone --depth 1 --branch 0.14.0 https://github.com/open-quantum-safe/liboqs.git && \
    test "$(git -C liboqs rev-parse HEAD)" = 94b421ebb82405c843dba4e9aa521a56ee5a333d && \
    cmake -S liboqs -B liboqs/build -GNinja -DBUILD_SHARED_LIBS=ON -DOQS_BUILD_ONLY_LIB=ON \
      -DOQS_MINIMAL_BUILD="SIG_ml_dsa_44" && \
    cmake --build liboqs/build && cmake --install liboqs/build && ldconfig
ENV LD_LIBRARY_PATH=/usr/local/lib
RUN git clone https://github.com/open-quantum-safe/liboqs-python.git && \
    git -C liboqs-python checkout 7a788e3fe4c50f5f96b2f0637cc469d85a5b0b71 && \
    pip3 install --no-cache-dir ./liboqs-python
