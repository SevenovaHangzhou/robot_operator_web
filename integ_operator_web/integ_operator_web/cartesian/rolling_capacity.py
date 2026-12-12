"""Point admission from live Rolling parameters, independent of the wire sequence."""


def point_capacity(parameters):
    capacity = parameters['buffer_capacity']
    if type(capacity) is not int or capacity < 0 or capacity == 1:
        raise ValueError('invalid Rolling buffer_capacity')
    limits = [capacity] if capacity else []
    queued = parameters.get('queued_source_enabled', False)
    if type(queued) is not bool:
        raise ValueError('invalid Rolling queued_source_enabled')
    if queued:
        budget = parameters['queued_source_input_point_capacity']
        if type(budget) is not int or budget < 2:
            raise ValueError('invalid Rolling queued input point budget')
        limits.append(budget)
    return min(limits) if limits else None
