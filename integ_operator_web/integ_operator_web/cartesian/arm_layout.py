"""Explicit deployment frames, bound to the live controller joint order."""
from .errors import JogError
from .model import Chain


def model_chains(xml, settings):
    chains = {side: Chain(xml, settings['base_frame'], tip, margin=0)
              for side, tip in settings['arms'].items()}
    if not chains or any(len(chain.names) != 7 for chain in chains.values()):
        raise JogError('real_axes', '末端配置需要完整的 7 轴机械臂链')
    return chains


class ArmLayout:
    def __init__(self, xml, names, settings, *, observation_only=False):
        self.model_chains = model_chains(xml, settings)
        self.names = tuple(names)
        if ((not observation_only and len(self.names) not in (7, 14))
                or len(set(self.names)) != len(self.names)):
            raise JogError('real_axes', '受控轴必须为完整单臂或双臂，且不能重复')
        selected = set(self.names)
        self.chains = {side: chain for side, chain in self.model_chains.items()
                       if set(chain.names) <= selected}
        covered = {n for chain in self.chains.values() for n in chain.names}
        if not self.chains or (not observation_only and selected != covered):
            raise JogError('real_axes', '末端链与运行控制器关节不一致')
        if observation_only:
            import xml.etree.ElementTree as ET
            model_names = {j.get('name') for j in ET.fromstring(xml).findall('joint')
                           if j.get('type') in ('revolute', 'prismatic')}
            if not selected <= model_names:
                raise JogError('real_axes', '观测轴不在运行模型中')
        self.kind = 'dual' if len(self.chains) == 2 else next(iter(self.chains))
