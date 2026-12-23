"""The web admission follows the bounded Rolling controller buffer."""

import pytest

from integ_operator_web.cartesian.rolling_capacity import point_capacity


@pytest.mark.parametrize("capacity", [2, 64, 256])
def test_accepts_controller_buffer_range(capacity):
    assert point_capacity({"buffer_capacity": capacity}) == capacity


@pytest.mark.parametrize("capacity", [0, 1, 257, -1, True, 64.0])
def test_rejects_values_the_controller_cannot_configure(capacity):
    with pytest.raises(ValueError, match="buffer_capacity"):
        point_capacity({"buffer_capacity": capacity})
