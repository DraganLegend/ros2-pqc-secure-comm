set -e
git clone --depth 1 --branch 0.14.0 https://github.com/open-quantum-safe/liboqs.git /tmp/liboqs
cmake -S /tmp/liboqs -B /tmp/liboqs/build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON \
  -DOQS_BUILD_ONLY_LIB=ON -DOQS_MINIMAL_BUILD="SIG_ml_dsa_44;KEM_ml_kem_768"
cmake --build /tmp/liboqs/build -j"$(nproc)"
cmake --install /tmp/liboqs/build
ldconfig
grep -c "define OQS_ENABLE_KEM_ml_kem_768" /usr/local/include/oqs/oqsconfig.h
