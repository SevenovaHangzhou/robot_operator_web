// Robot Model view: the whole vehicle at the measured pose (solid) and the controlled
// arm at the target pose (translucent ghost).
import * as THREE from "./vendor/three.module.min.js";
import { OrbitControls } from "./vendor/OrbitControls.js";
import URDFLoader from "./vendor/URDFLoader.js";
import { parseRobot, disposeRobots } from "../mesh_loading.mjs";
import { TcpOverlay } from "../tcp-overlay.mjs";

// Geometry is shared by the measured/target copies; do not retain raw STL buffers.
THREE.Cache.enabled = false;

// Same body material and lighting as the status page's whole-robot view.
const MEASURED = { color: 0x7a8696, metalness: 0.4, roughness: 0.45 };
const GHOST = { color: 0xa99bff, transparent: true, opacity: 0.38, depthWrite: false };

export class ArmViewer {
  constructor(container) {
    this.container = container;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    container.appendChild(this.renderer.domElement);
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(40, 1, 0.01, 50);
    this.camera.up.set(0, 0, 1); // URDF is Z-up
    this.camera.position.set(1.4, -1.6, 1.1);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.needsDraw = true;
    this.controls.addEventListener('change', () => { this.needsDraw = true; });
    this.tcp = new TcpOverlay(this.scene, () => { this.needsDraw = true; });
    this.scene.add(new THREE.HemisphereLight(0xd8d3f5, 0x101323, 1.6));
    const key = new THREE.DirectionalLight(0xffffff, 1.8);
    key.position.set(2.5, -2.5, 4);
    this.scene.add(key);
    const rim = new THREE.DirectionalLight(0x7cc4ff, 1.4);
    rim.position.set(-3, 3, 1.5);
    this.scene.add(rim);
    // Violet fill and blue rim reflect the original console palette on the metal.
    const fill = new THREE.DirectionalLight(0xa99bff, 1.15);
    fill.position.set(3, 2, 2);
    this.scene.add(fill);
    this.scene.add(floorRings());
    this.scene.add(new THREE.AxesHelper(0.15));
    this.measured = null;
    this.ghost = null;
    new ResizeObserver(() => this.resize()).observe(container);
    this.resize();
    let lastDraw = -Infinity;
    const loop = (time) => {
      this.controls.update();
      if (!document.hidden && this.needsDraw && time-lastDraw >= 50) {
        this.renderer.render(this.scene, this.camera);
        if (this.loadingStarted != null && this.measured) {
          this.metrics = {...this.measured.userData.loading, first_frame_ms: performance.now() - this.loadingStarted};
          this.loadingStarted = null;
        }
        this.needsDraw = false; lastDraw = time;
      }
      requestAnimationFrame(loop);
    };
    loop();
  }

  resize() {
    const { clientWidth: w, clientHeight: h } = this.container;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.needsDraw = true;
  }

  async load(urdf, armLinks = [], onProgress) {
    const started = performance.now();
    const keep = new Set(armLinks);
    const measured = await parseRobot(new URDFLoader(new THREE.LoadingManager()), urdf, 2, onProgress);
    // URDFRobot.clone rebuilds the joint/link maps, while THREE.Mesh.clone shares
    // geometry. Targets can move independently without decoding a second robot.
    const ghost = measured.clone();
    const measuredMaterial = new THREE.MeshStandardMaterial(MEASURED);
    const ghostMaterial = new THREE.MeshStandardMaterial(GHOST);
    const replaced = new Set();
    measured.traverse((child) => {
      if (child.isMesh) { for (const material of [child.material].flat()) replaced.add(material); child.material = measuredMaterial; }
    });
    ghost.traverse((child) => { if (child.isMesh) child.material = ghostMaterial; });
    for (const material of replaced) material?.dispose();
    if (keep.size) {
      ghost.traverse((child) => {
        if (child.isURDFVisual && !(child.parent && keep.has(child.parent.urdfName))) {
          child.visible = false;
        }
      });
    }
    for (const previous of [this.measured, this.ghost]) {
      if (previous) this.scene.remove(previous);
    }
    disposeRobots([this.measured, this.ghost]);
    this.measured = measured;
    this.loadingStarted = started;
    this.ghost = ghost;
    this.scene.add(measured, ghost);
    this.frame(measured);
    this.tcp.setReach(null);
    this.needsDraw = true;
  }

  frame(robot) {
    // Fit the bounding sphere into the narrower of the vertical and horizontal fields of view.
    const box = new THREE.Box3().setFromObject(robot);
    if (box.isEmpty()) return;
    const sphere = box.getBoundingSphere(new THREE.Sphere());
    const vertical = THREE.MathUtils.degToRad(this.camera.fov);
    const horizontal = 2 * Math.atan(Math.tan(vertical / 2) * this.camera.aspect);
    const distance = (sphere.radius / Math.sin(Math.min(vertical, horizontal) / 2)) * 1.05;
    const direction = new THREE.Vector3(0.9, -1.1, 0.6).normalize();
    this.controls.target.copy(sphere.center);
    this.camera.position.copy(sphere.center).addScaledVector(direction, distance);
    this.camera.near = distance / 100;
    this.camera.far = distance * 20;
    this.camera.updateProjectionMatrix();
    this.needsDraw = true;
  }

  setMeasured(values) { apply(this.measured, values); this.needsDraw = true; }

  setCartesianMode(enabled) {
    this.cartesianMode = enabled; this.tcp.setEnabled(enabled);
    if (this.ghost) this.ghost.visible = !enabled;
    this.needsDraw = true;
  }

  updateCartesian(state) {
    const values = Object.fromEntries((state.model_joint_names || state.joint_names)
      .map((name, i) => [name, (state.model_q_rad || state.q_rad)[i]]));
    this.setMeasured(values); this.tcp.update(this.measured, state);
    this.renderer.domElement.dataset.activeArm = state.selected_arm;
    this.renderer.domElement.dataset.activeTip = state.tip;
  }

  setGhost(values, visible) {
    if (!this.ghost) return;
    this.ghost.visible = visible && !this.cartesianMode;
    if (visible) apply(this.ghost, values);
    this.needsDraw = true;
  }
}

function apply(robot, values) {
  if (!robot) return;
  for (const [name, value] of Object.entries(values)) {
    if (Number.isFinite(value) && robot.joints[name]) robot.joints[name].setJointValue(value);
  }
}

// Floor rings and cross of the status page's view (same radii and colours).
function floorRings() {
  const group = new THREE.Group();
  const ring = (radius, color, opacity) => {
    const points = [];
    for (let i = 0; i <= 160; i++) {
      const angle = (i / 160) * Math.PI * 2;
      points.push(new THREE.Vector3(Math.cos(angle) * radius, Math.sin(angle) * radius, 0.002));
    }
    group.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(points),
      new THREE.LineBasicMaterial({ color, transparent: true, opacity })));
  };
  ring(0.55, 0x7cc4ff, 0.9);
  for (const radius of [0.85, 1.3, 1.9]) ring(radius, 0x2b3340, 1);
  const cross = [[-1.9, 0], [1.9, 0], [0, -1.9], [0, 1.9]].map(([x, y]) => new THREE.Vector3(x, y, 0.002));
  group.add(new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(cross),
    new THREE.LineBasicMaterial({ color: 0x2b3340 })));
  return group;
}
