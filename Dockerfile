FROM ros:humble-ros-base-jammy

SHELL ["/bin/bash", "-c"]

ARG LIBOQS_VERSION=0.14.0

RUN apt-get update && apt-get install -y \
    build-essential \
    cmake \
    ninja-build \
    git \
    python3-pip \
    python3-colcon-common-extensions \
    python3-pytest \
    python3-yaml \
    libssl-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt

RUN git clone --depth 1 --branch "$LIBOQS_VERSION" https://github.com/open-quantum-safe/liboqs.git && \
    cmake -S liboqs -B liboqs/build \
      -GNinja \
      -DBUILD_SHARED_LIBS=ON \
      -DOQS_BUILD_ONLY_LIB=ON \
      -DOQS_MINIMAL_BUILD="KEM_ml_kem_768;SIG_ml_dsa_44" && \
    cmake --build liboqs/build && \
    cmake --install liboqs/build && \
    ldconfig

ENV LD_LIBRARY_PATH=/usr/local/lib

RUN pip3 install --no-cache-dir pytest pyyaml
# Pinned: versions before 4c3b30a do not check key lengths before calling liboqs.
RUN git clone https://github.com/open-quantum-safe/liboqs-python.git && \
    cd liboqs-python && \
    git checkout 7a788e3fe4c50f5f96b2f0637cc469d85a5b0b71 && \
    pip3 install .

WORKDIR /ros2_ws

CMD ["bash"]
