# 以 review/env/setup.sh 建立的映像為基礎，只補上 ML-KEM-768（原映像的 liboqs 只含 ML-DSA-44）。
FROM ros2-pqc-review:humble
RUN cmake -S /opt/liboqs -B /opt/liboqs/build-fast -GNinja -DBUILD_SHARED_LIBS=ON -DOQS_BUILD_ONLY_LIB=ON \
      -DOQS_MINIMAL_BUILD="KEM_ml_kem_768;SIG_ml_dsa_44" \
 && cmake --build /opt/liboqs/build-fast && cmake --install /opt/liboqs/build-fast && ldconfig
