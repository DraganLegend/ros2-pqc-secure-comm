"""Python access to the secure channel. See docs/fast_channel_zh.md.

There is no unprotected mode: opening a channel that is not configured raises RuntimeError.
"""

import struct
from typing import Tuple

from geometry_msgs.msg import Twist

from ros2_pqc_fast._native import Receiver, Sender, generate_keys, sign_message, verify_audit, verify_message

__all__ = ['Receiver', 'Sender', 'generate_keys', 'sign_message', 'verify_message', 'verify_audit',
           'encode_twist', 'decode_twist', 'TWIST']

TWIST = 'geometry_msgs/msg/Twist'
_TWIST = struct.Struct('<6d')


def encode_twist(message: Twist) -> bytes:
    """Same payload as the C++ ros2_pqc_fast::Publisher<Twist>."""
    linear, angular = message.linear, message.angular
    values = (linear.x, linear.y, linear.z, angular.x, angular.y, angular.z)
    if not _finite(values):
        raise ValueError('refusing a command with NaN or infinity')
    return _TWIST.pack(*values)


def decode_twist(payload: bytes) -> Twist:
    message = Twist()
    values: Tuple[float, ...] = _TWIST.unpack(payload)
    if not _finite(values):
        raise ValueError('command contains NaN or infinity')
    linear, angular = message.linear, message.angular
    linear.x, linear.y, linear.z, angular.x, angular.y, angular.z = values
    return message


def _finite(values: Tuple[float, ...]) -> bool:
    return all(value - value == 0.0 for value in values)
