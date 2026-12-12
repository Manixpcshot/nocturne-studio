import { Box3, Color, DirectionalLight, Group, HemisphereLight, Mesh, PerspectiveCamera, Scene, Vector3, WebGLRenderer } from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

export async function renderMesh(container: HTMLElement, data: ArrayBuffer, label: string) {
  const { scene: model } = await new GLTFLoader().parseAsync(data, '');
  const disposeModel = () => model.traverse(object => {
    if (!(object instanceof Mesh)) return;
    object.geometry.dispose();
    const materials = Array.isArray(object.material) ? object.material : [object.material];
    materials.forEach(material => material.dispose());
  });
  let renderer: WebGLRenderer;
  try { renderer = new WebGLRenderer({ antialias: true }); }
  catch (error) { disposeModel(); throw error; }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.domElement.setAttribute('aria-label', label);
  renderer.domElement.setAttribute('role', 'img');
  container.append(renderer.domElement);
  const scene = new Scene();
  scene.background = new Color('#141821');
  const frame = new Group();
  const bounds = new Box3().setFromObject(model);
  const size = bounds.getSize(new Vector3()).length() || 1;
  model.position.sub(bounds.getCenter(new Vector3()));
  frame.scale.setScalar(2 / size);
  frame.add(model);
  scene.add(frame, new HemisphereLight('#ffffff', '#64718b', 2));
  const light = new DirectionalLight('#ffffff', 2.4);
  light.position.set(3, 5, 4);
  scene.add(light);
  const camera = new PerspectiveCamera(38, 1, .01, 50);
  camera.position.set(2.4, 1.6, 3.2);
  const draw = () => renderer.render(scene, camera);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.minDistance = .7;
  controls.maxDistance = 9;
  controls.addEventListener('change', draw);
  const resize = () => {
    const width = Math.max(1, container.clientWidth);
    const height = Math.max(1, container.clientHeight);
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    draw();
  };
  const observer = new ResizeObserver(resize);
  observer.observe(container);
  controls.update();
  resize();
  return () => {
    observer.disconnect();
    controls.dispose();
    renderer.dispose();
    disposeModel();
    renderer.domElement.remove();
  };
}
