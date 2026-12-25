// Python bindings. A plain extension module rather than ctypes: far less code runs per command, which
// matters because most of it is out of the cache after an idle period.
#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <algorithm>
#include <cerrno>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <memory>

#include <fcntl.h>
#include <unistd.h>

#include "ros2_pqc_fast/channel.hpp"

namespace {

void to_stderr(bool error, const std::string& text) {
  std::fprintf(stderr, "[ros2_pqc_fast] %s%s\n", error ? "ERROR: " : "", text.c_str());
}

PyObject* raise(const std::exception& exc) {
  PyErr_SetString(PyExc_RuntimeError, exc.what());
  return nullptr;
}

// Releases the GIL for its lifetime.
struct Unlocked {
  Unlocked() : state(PyEval_SaveThread()) {}
  ~Unlocked() { PyEval_RestoreThread(state); }
  PyThreadState* state;
};

// Ends a wait whose signal handler raised, for example KeyboardInterrupt. The Python error stays set.
struct Interrupted {};

// Calls wait(milliseconds) in short pieces until it returns true or the time is up, so that Ctrl-C works during
// long waits as well.
template <typename Wait>
bool wait_in_pieces(Unlocked& unlocked, double seconds, const Wait& wait) {
  constexpr int kPiece = 100;
  auto left = static_cast<int64_t>(std::clamp(seconds, 0.0, 1e9) * 1000);
  for (;; left -= kPiece) {
    if (wait(static_cast<int>(std::min<int64_t>(left, kPiece)))) return true;
    if (left <= kPiece) return false;
    PyEval_RestoreThread(unlocked.state);
    const bool stop = PyErr_CheckSignals() != 0;
    unlocked.state = PyEval_SaveThread();
    if (stop) throw Interrupted{};
  }
}

bool valid_timeout(double seconds) {
  if (std::isnan(seconds)) PyErr_SetString(PyExc_ValueError, "the timeout is not a number");
  return !std::isnan(seconds);
}

template <typename T>
struct Object {
  PyObject_HEAD
  std::shared_ptr<T> channel;  // calls hold a copy, so close() cannot pull it away from under them
  uint8_t* buffer;
  bool busy;
  pqcf::Received last;
};

template <typename T>
int init(PyObject* self, PyObject* args, PyObject* kwargs) {
  auto* object = reinterpret_cast<Object<T>*>(self);
  const char *topic, *type, *config = "";
  static const char* names[] = {"topic", "type_name", "config", nullptr};
  if (!PyArg_ParseTupleAndKeywords(args, kwargs, "ss|s", const_cast<char**>(names), &topic, &type, &config)) return -1;
  if (object->channel) {
    PyErr_SetString(PyExc_RuntimeError, "already open");
    return -1;
  }
  try {
    if (!object->buffer) object->buffer = new uint8_t[pqcf::kMaxPayload];
    object->channel = std::make_shared<T>(pqcf::Config::load(config, topic), topic, type, to_stderr);
    return 0;
  } catch (const std::exception& exc) {
    raise(exc);
    return -1;
  }
}

template <typename T>
PyObject* close_channel(PyObject* self, PyObject*) {
  auto* object = reinterpret_cast<Object<T>*>(self);
  auto channel = std::move(object->channel);
  object->channel.reset();
  if (channel) {
    Unlocked unlocked;
    channel.reset();
  }
  Py_RETURN_NONE;
}

template <typename T>
void dealloc(PyObject* self) {
  Py_XDECREF(close_channel<T>(self, nullptr));
  auto* object = reinterpret_cast<Object<T>*>(self);
  delete[] object->buffer;
  object->channel.~shared_ptr();
  object->last.~Received();
  PyTypeObject* type = Py_TYPE(self);
  type->tp_free(self);
  Py_DECREF(type);
}

template <typename T>
PyObject* allocate(PyTypeObject* type, PyObject*, PyObject*) {
  PyObject* self = type->tp_alloc(type, 0);
  if (self) {
    auto* object = reinterpret_cast<Object<T>*>(self);
    new (&object->channel) std::shared_ptr<T>;
    new (&object->last) pqcf::Received;
  }
  return self;
}

template <typename T>
std::shared_ptr<T> channel_of(PyObject* self) {
  auto channel = reinterpret_cast<Object<T>*>(self)->channel;
  if (!channel) PyErr_SetString(PyExc_RuntimeError, "channel is closed");
  return channel;
}

PyObject* send(PyObject* self, PyObject* arg) {
  auto sender = channel_of<pqcf::Sender>(self);
  char* data;
  Py_ssize_t len;
  if (!sender || PyBytes_AsStringAndSize(arg, &data, &len) != 0) return nullptr;
  try {
    // Takes about a microsecond, so the GIL is kept.
    return PyBool_FromLong(sender->send(reinterpret_cast<uint8_t*>(data), static_cast<size_t>(len)));
  } catch (const std::exception& exc) {
    return raise(exc);
  }
}

PyObject* wait_ready(PyObject* self, PyObject* arg) {
  auto sender = channel_of<pqcf::Sender>(self);
  const double seconds = PyFloat_AsDouble(arg);
  if (!sender || PyErr_Occurred() || !valid_timeout(seconds)) return nullptr;
  bool ready = false, interrupted = false;
  {
    Unlocked unlocked;
    try {
      ready = wait_in_pieces(unlocked, seconds, [&](int ms) { return sender->wait_ready(ms); });
    } catch (const Interrupted&) {
      interrupted = true;
    }
    sender.reset();  // may be the last reference; destroying it waits for threads
  }
  return interrupted ? nullptr : PyBool_FromLong(ready);
}

PyObject* uses_shared_memory(PyObject* self, PyObject*) {
  auto sender = channel_of<pqcf::Sender>(self);
  return sender ? PyBool_FromLong(sender->uses_shared_memory()) : nullptr;
}

PyObject* to_python(PyObject* decode, const uint8_t* data, const pqcf::Received& info) {
  PyObject* payload = PyBytes_FromStringAndSize(reinterpret_cast<const char*>(data), static_cast<Py_ssize_t>(info.len));
  if (payload && decode) {
    PyObject* message = PyObject_CallOneArg(decode, payload);
    Py_DECREF(payload);
    payload = message;
  }
  if (!payload) return nullptr;
  return Py_BuildValue("(Ns#s#KL)", payload, info.source.first.data(),
                       static_cast<Py_ssize_t>(info.source.first.size()), info.source.second.data(),
                       static_cast<Py_ssize_t>(info.source.second.size()),
                       static_cast<unsigned long long>(info.counter), static_cast<long long>(info.age_ns));
}

PyObject* receive(PyObject* self, PyObject* args) {
  auto receiver = channel_of<pqcf::Receiver>(self);
  double seconds;
  PyObject* decode = nullptr;
  if (!receiver || !PyArg_ParseTuple(args, "d|O", &seconds, &decode)) return nullptr;
  if (!valid_timeout(seconds)) return nullptr;
  if (decode == Py_None) decode = nullptr;
  auto* object = reinterpret_cast<Object<pqcf::Receiver>*>(self);
  if (object->busy) {
    PyErr_SetString(PyExc_RuntimeError, "receive() is already running in another thread");
    return nullptr;
  }
  object->busy = true;
  uint8_t* buffer = object->buffer;
  pqcf::Received info;
  bool ok = false;
  bool interrupted = false;
  std::string error;
  {
    Unlocked unlocked;
    // The buffer still holds the previous command, which passed all checks. Decoding it again while
    // polling keeps the interpreter and the message class cached.
    const auto rehearse = [&] {
      PyEval_RestoreThread(unlocked.state);
      PyObject* result = to_python(decode, buffer, object->last);
      // Signal handlers run in here too. What they raise must reach the caller, or Ctrl-C would be lost.
      const bool stop = !result && !PyErr_ExceptionMatches(PyExc_Exception);
      if (!result && !stop) PyErr_Clear();
      Py_XDECREF(result);
      unlocked.state = PyEval_SaveThread();
      if (stop) throw Interrupted{};
    };
    try {
      const auto hook = decode && object->last.len ? std::function<void()>(rehearse) : nullptr;
      ok = wait_in_pieces(unlocked, seconds, [&](int ms) {
        return receiver->receive(buffer, pqcf::kMaxPayload, info, ms, hook);
      });
    } catch (const Interrupted&) {
      interrupted = true;
    } catch (const std::exception& exc) {
      error = exc.what();
    }
    receiver.reset();
  }
  object->busy = false;
  if (interrupted) return nullptr;
  if (!error.empty()) {
    PyErr_SetString(PyExc_RuntimeError, error.c_str());
    return nullptr;
  }
  if (!ok) Py_RETURN_NONE;
  object->last = info;
  return to_python(decode, buffer, info);
}

PyObject* stats(PyObject* self, PyObject*) {
  auto receiver = channel_of<pqcf::Receiver>(self);
  if (!receiver) return nullptr;
  const auto s = receiver->stats();
  const auto n = [](uint64_t value) { return static_cast<unsigned long long>(value); };
  return Py_BuildValue("{sKsKsKsKsKsKsKsKsKsK}", "accepted", n(s.accepted), "replayed", n(s.replayed), "expired",
                       n(s.expired), "forged", n(s.forged), "unknown_session", n(s.unknown_session), "handshakes",
                       n(s.handshakes), "handshakes_refused", n(s.handshakes_refused), "audited", n(s.audited),
                       "one_time_only", n(s.one_time_only), "unsigned", n(s.unsigned_commands));
}

void write_new(const char* path, const uint8_t* data, size_t len, mode_t mode) {
  const int fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, mode);
  if (fd < 0) throw pqcf::Error(std::string("cannot create ") + path + ": " + std::strerror(errno));
  const bool ok = write(fd, data, len) == static_cast<ssize_t>(len) && fsync(fd) == 0;
  close(fd);
  if (!ok) throw pqcf::Error(std::string("cannot write ") + path);
}

PyObject* generate_keys(PyObject*, PyObject* args) {
  const char *private_path, *public_path;
  if (!PyArg_ParseTuple(args, "ss", &private_path, &public_path)) return nullptr;
  pqcf::SigningKey key;
  PyObject* result = Py_None;
  try {
    key = pqcf::generate_signing_key();
    write_new(private_path, key.secret.data(), key.secret.size(), 0600);
    write_new(public_path, key.public_key.data(), key.public_key.size(), 0644);
  } catch (const std::exception& exc) {
    result = raise(exc);
  }
  pqcf::wipe(key.secret.data(), key.secret.size());
  Py_XINCREF(result);
  return result;
}

PyObject* verify_signed(PyObject* args, const char* label) {
  const uint8_t *key, *message, *signature;
  Py_ssize_t key_len, message_len, signature_len;
  if (!PyArg_ParseTuple(args, "y#y#y#", &key, &key_len, &message, &message_len, &signature, &signature_len)) {
    return nullptr;
  }
  return PyBool_FromLong(pqcf::verify(pqcf::Bytes(key, key + key_len), label,
                                      pqcf::Bytes(message, message + message_len), signature,
                                      static_cast<size_t>(signature_len)));
}

PyObject* sign_message(PyObject*, PyObject* args) {
  const uint8_t *key, *message;
  Py_ssize_t key_len, message_len;
  if (!PyArg_ParseTuple(args, "y#y#", &key, &key_len, &message, &message_len)) return nullptr;
  pqcf::Bytes secret(key, key + key_len);
  PyObject* result = nullptr;
  try {
    const auto sig = pqcf::sign_raw(secret, pqcf::Bytes(message, message + message_len));
    result = PyBytes_FromStringAndSize(reinterpret_cast<const char*>(sig.data()), static_cast<Py_ssize_t>(sig.size()));
  } catch (const std::exception& exc) {
    raise(exc);
  }
  pqcf::wipe(secret.data(), secret.size());
  return result;
}

PyObject* verify_message(PyObject*, PyObject* args) {
  const uint8_t *key, *message, *signature;
  Py_ssize_t key_len, message_len, signature_len;
  if (!PyArg_ParseTuple(args, "y#y#y#", &key, &key_len, &message, &message_len, &signature, &signature_len)) {
    return nullptr;
  }
  return PyBool_FromLong(pqcf::verify_raw(pqcf::Bytes(key, key + key_len), pqcf::Bytes(message, message + message_len),
                                          signature, static_cast<size_t>(signature_len)));
}

PyObject* verify_audit(PyObject*, PyObject* args) { return verify_signed(args, "ros2-pqc-fast audit"); }
PyObject* verify_one_time_keys(PyObject*, PyObject* args) { return verify_signed(args, "ros2-pqc-fast one-time keys"); }

PyMethodDef sender_methods[] = {
    {"send", send, METH_O, "send(payload: bytes) -> bool. False: no live session, nothing was sent."},
    {"wait_ready", wait_ready, METH_O, "wait_ready(timeout_s) -> bool"},
    {"uses_shared_memory", uses_shared_memory, METH_NOARGS, "uses_shared_memory() -> bool"},
    {"close", close_channel<pqcf::Sender>, METH_NOARGS, "close()"},
    {}};
PyMethodDef receiver_methods[] = {
    {"receive", receive, METH_VARARGS,
     "receive(timeout_s, decode=None) -> (payload, source_id, key_id, counter, age_ns) or None.\n"
     "With decode, returns decode(payload) in place of the payload. It is also called repeatedly with the previous\n"
     "payload to keep it cached, so it must not have side effects."},
    {"stats", stats, METH_NOARGS, "stats() -> dict"},
    {"close", close_channel<pqcf::Receiver>, METH_NOARGS, "close()"},
    {}};
PyMethodDef functions[] = {{"generate_keys", generate_keys, METH_VARARGS, "generate_keys(private_path, public_path)"},
                           {"sign_message", sign_message, METH_VARARGS,
                            "sign_message(private_key, message) -> bytes. ML-DSA-44. Put the purpose into the message."},
                           {"verify_message", verify_message, METH_VARARGS,
                            "verify_message(public_key, message, signature) -> bool"},
                           {"verify_audit", verify_audit, METH_VARARGS, "verify_audit(public_key, message, signature)"},
                           {"verify_one_time_keys", verify_one_time_keys, METH_VARARGS,
                            "verify_one_time_keys(public_key, message, signature)"},
                           {}};
PyModuleDef module = {PyModuleDef_HEAD_INIT, "_native", nullptr, -1, functions, nullptr, nullptr, nullptr, nullptr};

template <typename T>
bool add_type(PyObject* target, const char* name, const char* full_name, PyMethodDef* methods, const char* doc) {
  PyType_Slot slots[] = {{Py_tp_init, reinterpret_cast<void*>(init<T>)},
                         {Py_tp_dealloc, reinterpret_cast<void*>(dealloc<T>)},
                         {Py_tp_new, reinterpret_cast<void*>(allocate<T>)},
                         {Py_tp_methods, methods},
                         {Py_tp_doc, const_cast<char*>(doc)},
                         {0, nullptr}};
  PyType_Spec spec = {full_name, sizeof(Object<T>), 0, Py_TPFLAGS_DEFAULT, slots};
  PyObject* type = PyType_FromSpec(&spec);
  return type && PyModule_AddObject(target, name, type) == 0;
}

}  // namespace

PyMODINIT_FUNC PyInit__native() {
  PyObject* self = PyModule_Create(&module);
  if (!self) return nullptr;
  if (!add_type<pqcf::Sender>(self, "Sender", "ros2_pqc_fast.Sender", sender_methods,
                              "Sender(topic, type_name, config=''). Raises RuntimeError if not configured.") ||
      !add_type<pqcf::Receiver>(self, "Receiver", "ros2_pqc_fast.Receiver", receiver_methods,
                                "Receiver(topic, type_name, config=''). Call receive() continuously from one thread; "
                                "it also handles key exchange.")) {
    Py_DECREF(self);
    return nullptr;
  }
  return self;
}
