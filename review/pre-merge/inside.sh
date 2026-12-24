source /opt/ros/humble/setup.bash; source /ros2_ws/install/setup.bash
P=/ros2_ws/src/ros2_pqc_fast; mkdir -p /tmp/w; cd /tmp/w; mkdir -p src include; cp -r $P/include/. include/; cp $P/src/*.hpp $P/src/*.cpp src/
F="-w -std=c++17 -O1 -g -Iinclude -Isrc -pthread"; YL="$(find /opt/ros/humble /usr/lib -name libyaml-cpp.so | head -1)"
S="python3 -m ros2_pqc_fast.setup_cli --dir"
case $1 in
ring) g++ $F -fsanitize=address,undefined /p/ring_probe.cpp src/crypto.cpp src/config.cpp -o a -lcrypto -loqs "$YL" -lrt && chmod 755 a && ./a ;;
predictor) g++ $F -fsanitize=undefined /p/predictor_probe.cpp src/crypto.cpp src/one_time.cpp src/config.cpp -o a -lcrypto -loqs "$YL" && ./a ;;
python|sigint|sigint_fixed|pieces) $S r init --source-id robot_1 --scope /robot_1 >/dev/null; $S r channel /cmd_vel --listen 127.0.0.1:7000 >/dev/null
  $S c init --source-id commander_1 --scope /robot_1 >/dev/null; $S c channel /cmd_vel --to robot_1 --address 127.0.0.1:7000 >/dev/null
  $S r trust --source-id commander_1 --public-key c/identity-1.pub >/dev/null; $S c trust --source-id robot_1 --public-key r/identity-1.pub >/dev/null
  if [ $1 = sigint_fixed ]; then  # 只在容器內的複本試修，不改產品
    python3 - src/python.cpp <<'P'
import sys
p = sys.argv[1]; s = open(p).read()
def sub(a, b):
    global s; assert s.count(a) == 1, a; s = s.replace(a, b)
sub("      if (!result) PyErr_Clear();\n", "      const bool stop = !result && !PyErr_ExceptionMatches(PyExc_Exception);\n      if (!result && !stop) PyErr_Clear();\n")
sub("      unlocked.state = PyEval_SaveThread();\n", "      unlocked.state = PyEval_SaveThread();\n      if (stop) throw Interrupted{};\n")
sub("    } catch (const std::exception& exc) {\n      error = exc.what();\n    }\n    receiver.reset();", "    } catch (const Interrupted&) {\n      interrupted = true;\n    } catch (const std::exception& exc) {\n      error = exc.what();\n    }\n    receiver.reset();")
sub("  object->busy = false;\n", "  object->busy = false;\n  if (interrupted) return nullptr;\n")
sub("  std::string error;\n", "  std::string error;\n  bool interrupted = false;\n")
sub("// Releases the GIL for its lifetime.", "struct Interrupted {};\n\n// Releases the GIL for its lifetime.")
open(p, 'w').write(s)
P
    so="$(python3 -c 'from ros2_pqc_fast import _native; print(_native.__file__)')"
    g++ -w -std=c++17 -O2 -shared -fPIC -Iinclude -Isrc $(python3-config --includes) src/*.cpp -o "$so" -lcrypto -loqs "$YL" -lrt 2>build.log || { rm -f only; g++ -w -std=c++17 -O2 -shared -fPIC -Iinclude -Isrc $(python3-config --includes) $(ls src/{python,one_time,sender,receiver,crypto,config,ring}.cpp) -o "$so" -lcrypto -loqs "$YL" -lrt || exit 1; }
  fi
  [ $1 = pieces ] && { timeout 110 python3 /p/pieces_probe.py r/fast.yaml c/fast.yaml; exit; }
  case $1 in sigint*) python3 /p/sigint_probe.py r/fast.yaml c/fast.yaml; [ $1 = sigint ] && exit; ;; esac
  timeout 110 python3 -X dev /p/py_probe.py r/fast.yaml c/fast.yaml; echo "結束碼 $?" ;;
existing) cd /tmp; timeout 280 python3 -m pytest -q --no-header -p no:cacheprovider $P/test 2>&1 | tail -6 ;;
esac
