import test from 'node:test';
import assert from 'node:assert/strict';
import {parseRobot,disposeRobots} from '../web/mesh_loading.mjs';

test('mesh downloads/decodes are bounded and all must finish',async()=>{
  let active=0,peak=0,finished=0;
  const robot={traverse(){}};
  const loader={
    parse(){for(let i=0;i<7;i++)this.loadMeshCb(String(i),null,null,()=>finished++);return robot;},
    defaultMeshLoader(path,manager,material,done){active++;peak=Math.max(peak,active);setTimeout(()=>{active--;done({});},5);},
  };
  assert.equal(await parseRobot(loader,'model'),robot);
  assert.equal(finished,7);assert.equal(peak,2);
});

test('mesh failure is reported instead of a partially loaded success',async()=>{
  const loader={parse(){this.loadMeshCb('missing',null,null,()=>{});return {traverse(){}};},
    defaultMeshLoader(path,manager,material,done){setTimeout(()=>done(null,new Error('mesh failed')),1);}};
  await assert.rejects(parseRobot(loader,'model'),/mesh failed/);
});

test('meshless models resolve and shared GPU resources are disposed once',async()=>{
  const primitive={traverse(){}};
  assert.equal(await parseRobot({parse:()=>primitive},'primitive'),primitive);
  let geometries=0,materials=0;
  const geometry={dispose(){geometries++;}},material={dispose(){materials++;}};
  const copy={traverse(callback){callback({geometry,material});}};
  disposeRobots([copy,copy]);assert.equal(geometries,1);assert.equal(materials,1);
});
