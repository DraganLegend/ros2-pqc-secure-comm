# Unprotected topics stay on this host unless the operator decides otherwise.
# Set ROS_LOCALHOST_ONLY=0 before sourcing to allow them on the network.
if [ -z "${ROS_LOCALHOST_ONLY+x}" ]; then
  export ROS_LOCALHOST_ONLY=1
fi
