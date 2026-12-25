# Builds the .deb of pqc_fleet for one ROS 2 distribution. Use packaging/build.sh.
ARG BASE=ros:humble-ros-base-jammy
FROM ${BASE} AS build
SHELL ["/bin/bash", "-c"]
# Only for networks whose proxy re-signs TLS; empty otherwise.
COPY proxy-ca.crt /usr/local/share/ca-certificates/proxy-ca.crt
RUN update-ca-certificates >/dev/null
ARG LIBOQS_VERSION=0.14.0
ARG LIBOQS_COMMIT=94b421ebb82405c843dba4e9aa521a56ee5a333d
# Static, so the package brings no liboqs that could clash with another one. OQS_DIST_BUILD picks the CPU features
# at run time; without it the result only runs on CPUs like the one of the build machine.
RUN git -c advice.detachedHead=false clone -q --depth 1 --branch "$LIBOQS_VERSION" https://github.com/open-quantum-safe/liboqs.git /opt/liboqs && \
    test "$(git -C /opt/liboqs rev-parse HEAD)" = "$LIBOQS_COMMIT" && \
    { command -v ninja >/dev/null && G=-GNinja || G=; } && \
    cmake $G -S /opt/liboqs -B /opt/liboqs/build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DOQS_DIST_BUILD=ON \
      -DOQS_BUILD_ONLY_LIB=ON -DOQS_MINIMAL_BUILD="KEM_ml_kem_768;SIG_ml_dsa_44" && \
    cmake --build /opt/liboqs/build -j"$(nproc)" && cmake --install /opt/liboqs/build
COPY src /ws/src
COPY packaging /ws/packaging
COPY LICENSE /ws/
ARG VERSION=0.2.0
ARG COMMIT=unknown
RUN bash /ws/packaging/make_deb.sh "$VERSION" "$COMMIT"

FROM scratch
COPY --from=build /out/ /
