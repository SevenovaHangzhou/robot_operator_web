#!/usr/bin/env python3
"""Generate a separate, reproducible display cache from a deployed URDF and its STL visuals.

The URDF, collision geometry, units and control limits are never modified. The face
budget affects display detail only. Run offline before starting the web console.
"""

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import numpy as np
import trimesh


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def prepare(share, model, output, faces, max_bounds_drift):
    if faces < 4 or not 0 <= max_bounds_drift < 1:
        raise ValueError('faces must be at least 4; relative bounds drift must be in [0, 1)')
    output.mkdir(parents=True, exist_ok=False)
    assets = {}
    uris = sorted({mesh.attrib['filename'] for mesh in ET.parse(model).findall('.//visual/geometry/mesh')})
    for uri in uris:
        if not uri.lower().endswith('.stl'):
            continue
        prefix = 'package://robot_description/'
        if not uri.startswith(prefix):
            raise ValueError(f'unsupported display mesh URI: {uri}')
        source = (share / uri.removeprefix(prefix)).resolve()
        if not source.is_relative_to(share.resolve()):
            raise ValueError(f'mesh escapes model share: {uri}')
        mesh = trimesh.load_mesh(source)
        original = mesh
        before = len(mesh.faces)
        original_bounds = mesh.bounds.copy()
        if before > faces:
            mesh = mesh.simplify_quadric_decimation(face_count=faces)
        if not len(mesh.faces) or not np.isfinite(mesh.vertices).all():
            raise ValueError(f'invalid generated mesh: {uri}')
        # Record geometric drift for review; never rescale or silently recenter a mesh.
        bounds_delta = float(np.max(np.abs(mesh.bounds - original_bounds)))
        extent = float(np.max(original_bounds[1] - original_bounds[0]))
        retained = bounds_delta > extent * max_bounds_drift
        if retained:
            mesh = original
            bounds_delta = 0.0
        raw = trimesh.exchange.stl.export_stl(mesh)
        name = hashlib.sha256(raw).hexdigest() + '.stl'
        target = output / name
        target.write_bytes(raw)
        with (output / (name + '.gz')).open('wb') as stream:
            with gzip.GzipFile(filename='', fileobj=stream, mode='wb', mtime=0) as zipped:
                zipped.write(raw)
        assets[uri] = {'file': name, 'sha256': digest(target), 'source_sha256': digest(source),
                       'source_bytes': source.stat().st_size, 'bytes': len(raw),
                       'gzip_sha256': digest(output / (name + '.gz')),
                       'gzip_bytes': (output / (name + '.gz')).stat().st_size,
                       'source_faces': before, 'faces': len(mesh.faces),
                       'bounds_delta_mesh_units': bounds_delta, 'retained_original': retained}
        print(f'{len(assets)}/{len(uris)} {source.name}: {before} → {len(mesh.faces)} faces', flush=True)
    result = {'format': 1, 'model_sha256': digest(model), 'face_budget': faces, 'max_relative_bounds_drift': max_bounds_drift,
              'generator': {'trimesh': trimesh.__version__}, 'assets': assets}
    (output / 'manifest.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps({key: sum(a[key] for a in assets.values())
                      for key in ('source_bytes', 'bytes', 'gzip_bytes', 'source_faces', 'faces')}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--share', type=Path, required=True)
    parser.add_argument('--model', type=Path, required=True, help='URDF relative to --share')
    parser.add_argument('--output', type=Path, required=True, help='new directory; never overwritten')
    parser.add_argument('--faces', type=int, default=20000, help='target display faces per STL; disconnected detail can keep more')
    parser.add_argument('--max-relative-bounds-drift', type=float, default=0.05,
                        help='display quality bound; retain original if extent shifts by over this fraction')
    args = parser.parse_args()
    try:
        prepare(args.share, args.share / args.model, args.output, args.faces, args.max_relative_bounds_drift)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
