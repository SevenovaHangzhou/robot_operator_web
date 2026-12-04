// Bound the simultaneous downloads/decodes and finish only after all mesh callbacks.
export function parseRobot(loader, text, concurrency = 2) {
  return new Promise((resolve, reject) => {
    let robot, parsing = true, pending = 0, active = 0, failure = null;
    const queue = [];
    const settle = () => {
      if (parsing || pending) return;
      if (failure) { disposeRobots([robot]); reject(failure); }
      else resolve(robot);
    };
    const pump = () => {
      while (active < concurrency && queue.length) {
        const job = queue.shift();
        active++;
        let completed = false;
        const finish = (mesh, error) => {
          if (completed) return;
          completed = true;
          if (error) failure ||= error;
          try { job.done(mesh, error); } catch (error) { failure ||= error; }
          active--; pending--;
          pump(); settle();
        };
        try { loader.defaultMeshLoader(job.path, job.manager, job.material, finish); }
        catch (error) { finish(null, error); }
      }
    };
    loader.loadMeshCb = (path, manager, material, done) => {
      pending++;
      queue.push({ path, manager, material, done });
      pump();
    };
    try { robot = loader.parse(text, ""); } catch (error) { failure = error; }
    parsing = false;
    settle();
  });
}

export function disposeRobots(robots) {
  const geometries = new Set(), materials = new Set(), textures = new Set();
  for (const robot of robots) robot?.traverse((object) => {
    if (object.geometry) geometries.add(object.geometry);
    for (const material of [object.material].flat().filter(Boolean)) materials.add(material);
  });
  for (const material of materials) {
    for (const value of Object.values(material)) if (value?.isTexture) textures.add(value);
    material.dispose();
  }
  for (const texture of textures) texture.dispose();
  for (const geometry of geometries) geometry.dispose();
}
