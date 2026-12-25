#!/usr/bin/env bash
# Runs in the build container. Builds the three packages the way bloom does (into /opt/ros/$ROS_DISTRO) and packs them
# into one .deb.
set -euo pipefail
VERSION="$1"; COMMIT="$2"; PREFIX="/opt/ros/$ROS_DISTRO"; NAME="ros-$ROS_DISTRO-pqc-fleet"
ARCH="$(dpkg --print-architecture)"; CODENAME="$(. /etc/os-release && echo "$VERSION_CODENAME")"
ROOT=/stage; mkdir -p "$ROOT/DEBIAN" /out
export ROS_SECURITY_ENABLE=false  # the packages under build must not configure this shell
set +u; . "$PREFIX/setup.bash"; set -u
for package in ros2_pqc_fast rmw_pqc_cpp ros2_pqc_tool; do
  cmake -S "/ws/src/$package" -B "/ws/build/$package" -DCMAKE_BUILD_TYPE=RelWithDebInfo -DCMAKE_INSTALL_PREFIX="$PREFIX" \
    -DCMAKE_PREFIX_PATH="$PREFIX" -DBUILD_TESTING=OFF -DROS2_PQC_GATEWAY=OFF \
    -DCMAKE_CXX_FLAGS="-ffile-prefix-map=/ws=."
  cmake --build "/ws/build/$package" -j"$(nproc)"
  cmake --install "/ws/build/$package" >/dev/null                      # the next package needs it
  DESTDIR="$ROOT" cmake --install "/ws/build/$package" >/dev/null
done
install -Dm755 /ws/packaging/pqc_fleet.sh "$ROOT/usr/bin/pqc_fleet"
sed -i "s|@PREFIX@|$PREFIX|" "$ROOT/usr/bin/pqc_fleet"
DOC="$ROOT/usr/share/doc/$NAME"; mkdir -p "$DOC"
{ cat /ws/LICENSE; printf '\n\n---- liboqs %s, linked into libros2_pqc_fast.so ----\n\n' "$(git -C /opt/liboqs describe --tags)"; cat /opt/liboqs/LICENSE.txt; } >"$DOC/copyright"
find "$ROOT$PREFIX" -name '*.so*' -type f -exec strip --strip-unneeded {} +
find "$ROOT" -name '__pycache__' -prune -o -name '*.pyc' -print | { ! grep .; }  # none is expected

# Libraries of Ubuntu. What belongs to ROS has no shlibs data and is listed by hand.
mkdir -p /tmp/shlibs/debian; cd /tmp/shlibs; printf 'Source: x\nPackage: x\nArchitecture: any\n' >debian/control
SHLIBS="$(dpkg-shlibdeps -O --ignore-missing-info -l"$PREFIX/lib" $(find "$ROOT$PREFIX" -name '*.so*' -type f) 2>/tmp/shlibs.log | sed 's/^shlibs:Depends=//')"
R="ros-$ROS_DISTRO"
cat >"$ROOT/DEBIAN/control" <<C
Package: $NAME
Version: $VERSION~$CODENAME
Architecture: $ARCH
Maintainer: $(sed -n 's/.*<maintainer email="\(.*\)">\(.*\)<.*/\2 <\1>/p' /ws/src/ros2_pqc_tool/package.xml)
Section: misc
Priority: optional
Installed-Size: $(du -sk "$ROOT" | cut -f1)
Depends: $SHLIBS, openssl, python3, python3-cryptography, python3-yaml, $R-geometry-msgs, $R-rclpy, $R-rmw, $R-rmw-fastrtps-cpp, $R-rmw-implementation, $R-ros-environment, $R-ros-workspace, $R-rosidl-typesupport-introspection-c, $R-rosidl-typesupport-introspection-cpp
Homepage: https://github.com/DraganLegend/ros2-pqc-secure-comm
Description: one command to protect a ROS 2 host with DDS Security (prototype)
 pqc_fleet sets up SROS2 for all topics, services and actions, admits other
 hosts with a pairing code, and can add a post-quantum signature to every
 command. SROS2 itself is not post-quantum.
 .
 Installing this package changes nothing for ROS 2 nodes until
 "pqc_fleet secure" or "pqc_fleet join" is run. It contains no keys.
 .
 Built from commit $COMMIT.
C
install -m755 /ws/packaging/prerm "$ROOT/DEBIAN/prerm"
install -m755 /ws/packaging/postinst "$ROOT/DEBIAN/postinst"
(cd "$ROOT" && find usr opt -type f -print0 | sort -z | xargs -0 md5sum >DEBIAN/md5sums)

# No key may ever be in the package.
if find "$ROOT" \( -name '*.key' -o -name '*.pem' -o -name '*.p7s' \) | grep . || grep -rlE -- '-----BEGIN [A-Z ]*PRIVATE KEY-----' "$ROOT"; then
  echo 'key material in the package' >&2; exit 1
fi
chmod -R u=rwX,go=rX "$ROOT"
dpkg-deb --root-owner-group -Zxz --build "$ROOT" "/out/${NAME}_${VERSION}~${CODENAME}_$ARCH.deb"
dpkg-deb -I /out/*.deb; dpkg-deb -c /out/*.deb
