# Three.js glTF & Skeletal Animation Integration Patterns

Copy-ready Three.js patterns for loading, cloning, animating, equipping, and colliding `model-designer` `.glb` + `.meta.json` v1.1 asset bundles.

---

## 1. Scene Renderer & Lighting Setup (Matches Normalized `metallic=0.0` GLBs)

`model-designer` normalizes PBR materials (`metallicFactor: 0.0`, `roughnessFactor: 0.8` by default) so models render cleanly under standard Three.js directional + hemisphere lighting without requiring an HDRI environment map.

```javascript
import * as THREE from 'three';

export function createGameRendererAndLights(scene, container = document.body) {
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setSize(window.innerWidth, window.innerHeight);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  container.appendChild(renderer.domElement);

  // Soft sky/ground fill so shadowed sides of generated textures stay readable
  const hemiLight = new THREE.HemisphereLight(0xffffff, 0x445566, 0.85);
  hemiLight.position.set(0, 25, 0);
  scene.add(hemiLight);

  // Key sun light with soft shadows
  const sunLight = new THREE.DirectionalLight(0xfff6e8, 1.6);
  sunLight.position.set(12, 22, 14);
  sunLight.castShadow = true;
  sunLight.shadow.mapSize.set(2048, 2048);
  sunLight.shadow.camera.near = 0.5;
  sunLight.shadow.camera.far = 80;
  const d = 25;
  sunLight.shadow.camera.left = -d;
  sunLight.shadow.camera.right = d;
  sunLight.shadow.camera.top = d;
  sunLight.shadow.camera.bottom = -d;
  scene.add(sunLight);

  return { renderer, hemiLight, sunLight };
}
```

---

## 2. `CharacterAnimator` (`AnimationMixer` + Cross-Fade + Zero Foot-Sliding Stride Sync)

Reads `meta.animation_clips` (`{ name, duration_s, loop, estimated_stride_m }`) emitted by `animate_3d_asset` so locomotion playback rate matches world-space velocity with zero foot sliding:

```javascript
import * as THREE from 'three';

export class CharacterAnimator {
  /**
   * @param {THREE.Object3D} skinnedRoot - Cloned visual scene (via SkeletonUtils.clone)
   * @param {THREE.AnimationClip[]} clips - gltf.animations array
   * @param {object} meta - Parsed <name>.meta.json manifest
   */
  constructor(skinnedRoot, clips, meta = {}) {
    this.mixer = new THREE.AnimationMixer(skinnedRoot);
    this.actions = new Map();
    this.clipMeta = new Map();
    this.currentName = null;
    this._oneShotListener = null;

    for (const cm of meta.animation_clips || []) {
      this.clipMeta.set(cm.name, cm);
    }

    for (const clip of clips) {
      const action = this.mixer.clipAction(clip);
      const cm = this.clipMeta.get(clip.name);
      if (cm && cm.loop === false) {
        action.setLoop(THREE.LoopOnce, 1);
        action.clampWhenFinished = true;
      } else {
        action.setLoop(THREE.LoopRepeat, Infinity);
      }
      this.actions.set(clip.name, action);
    }
  }

  has(name) {
    return this.actions.has(name);
  }

  /** Smoothly cross-fade to a looping or state animation clip. */
  play(name, fadeSeconds = 0.18, timeScale = 1.0) {
    const next = this.actions.get(name);
    if (!next) return false;
    next.timeScale = timeScale;

    if (this.currentName === name) return true;

    const prev = this.currentName ? this.actions.get(this.currentName) : null;
    next.reset().setEffectiveWeight(1.0).play();
    if (prev && prev !== next) {
      prev.crossFadeTo(next, fadeSeconds, false);
    }
    this.currentName = name;
    return true;
  }

  /**
   * Play a non-looping action (Jump, Sword_Attack, Roll, Pistol_Shoot, Death)
   * and optionally transition to `fallbackLoopName` (e.g. 'Idle') when finished.
   */
  playOneShot(name, { fadeSeconds = 0.12, fallbackLoopName = null, onFinished = null } = {}) {
    const action = this.actions.get(name);
    if (!action) return false;

    if (this._oneShotListener) {
      this.mixer.removeEventListener('finished', this._oneShotListener);
      this._oneShotListener = null;
    }

    action.setLoop(THREE.LoopOnce, 1);
    action.clampWhenFinished = true;
    action.timeScale = 1.0;

    const prev = this.currentName ? this.actions.get(this.currentName) : null;
    action.reset().setEffectiveWeight(1.0).play();
    if (prev && prev !== action) {
      prev.crossFadeTo(action, fadeSeconds, false);
    }
    this.currentName = name;

    this._oneShotListener = (e) => {
      if (e.action !== action) return;
      this.mixer.removeEventListener('finished', this._oneShotListener);
      this._oneShotListener = null;
      if (onFinished) onFinished();
      if (fallbackLoopName) this.play(fallbackLoopName, 0.18);
    };
    this.mixer.addEventListener('finished', this._oneShotListener);
    return true;
  }

  /**
   * Match walk/run/trot playback speed to actual entity movement speed (m/s)
   * using `estimated_stride_m` and `duration_s` from <name>.meta.json.
   */
  syncLocomotionSpeed(clipName, currentSpeedMps, minScale = 0.55, maxScale = 2.0) {
    const action = this.actions.get(clipName);
    const cm = this.clipMeta.get(clipName);
    if (!action || !cm) return;

    const stride = cm.estimated_stride_m || 0;
    const duration = cm.duration_s || 0;
    if (stride > 0.08 && duration > 0.05) {
      const naturalSpeedMps = stride / duration;
      const ratio = currentSpeedMps / naturalSpeedMps;
      action.timeScale = THREE.MathUtils.clamp(ratio, minScale, maxScale);
    }
  }

  update(dt) {
    this.mixer.update(dt);
  }
}
```

---

## 3. Unified `AssetRegistry` (`SkeletonUtils.clone` for Skinned Meshes!)

**CRITICAL:** Never call `template.scene.clone(true)` on a rigged `SkinnedMesh`—standard `.clone()` shares the original skeleton reference across instances! Always clone rigged assets with `SkeletonUtils.clone(template.scene)`.

```javascript
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import * as SkeletonUtils from 'three/addons/utils/SkeletonUtils.js';
import { CharacterAnimator } from './CharacterAnimator.js';

export class AssetRegistry {
  constructor(baseUrl = '/models') {
    this.baseUrl = baseUrl.replace(/\/$/, '');
    this.loader = new GLTFLoader();
    this.templates = new Map();
  }

  async load(name) {
    if (this.templates.has(name)) return this.templates.get(name);

    const [gltf, metaRes] = await Promise.all([
      this.loader.loadAsync(`${this.baseUrl}/${name}.glb`),
      fetch(`${this.baseUrl}/${name}.meta.json`),
    ]);
    const meta = await metaRes.json();

    let hasSkinnedMesh = false;
    gltf.scene.traverse((child) => {
      if (child.isMesh) {
        child.castShadow = true;
        child.receiveShadow = true;
        if (child.isSkinnedMesh) {
          hasSkinnedMesh = true;
          // Prevent frustum-culling popouts when limbs swing outside rest bounds
          child.frustumCulled = false;
        }
      }
    });

    const entry = {
      scene: gltf.scene,
      animations: gltf.animations || [],
      hasSkinnedMesh,
      meta,
    };
    this.templates.set(name, entry);
    return entry;
  }

  /**
   * Spawn an independent instance:
   *   entity.root     -> gameplay transform (position, rotation.y = heading; +Z is forward)
   *   entity.visual   -> cloned glTF scene (via SkeletonUtils.clone if skinned)
   *   entity.animator -> CharacterAnimator (null for static props)
   */
  instantiate(name, initialClip = 'Idle') {
    const template = this.templates.get(name);
    if (!template) throw new Error(`Asset "${name}" not loaded in AssetRegistry.`);

    const root = new THREE.Group();
    const visual = template.hasSkinnedMesh
      ? SkeletonUtils.clone(template.scene)
      : template.scene.clone(true);
    root.add(visual);

    let animator = null;
    if (template.animations.length > 0) {
      animator = new CharacterAnimator(visual, template.animations, template.meta);
      if (initialClip && animator.has(initialClip)) {
        animator.play(initialClip, 0.0);
      }
    }

    return {
      root,
      visual,
      animator,
      meta: template.meta,
      collider: template.meta.collider,
      dimensions: template.meta.dimensions_m,
      sockets: template.meta.rig?.sockets || {},
    };
  }
}
```

---

## 4. Attaching Separate Weapons / Shields / Gear to Bone Sockets

Characters are generated unarmed in A-pose so weapons never fuse into torso geometry. Attach static weapon `.glb`s at runtime using `entity.sockets` (`meta.rig.sockets`):

```javascript
import * as THREE from 'three';

/**
 * Attach a static prop/weapon entity to a named socket on a rigged character.
 * Standard humanoid sockets: 'hand_r', 'hand_l', 'back', 'chest', 'head', 'hips'.
 */
export function attachToSocket(characterEntity, socketKey, propObject3D, {
  offset = [0, 0, 0],
  rotationDeg = [0, 0, 0],
} = {}) {
  const boneName = characterEntity.sockets[socketKey] || socketKey;
  const bone = characterEntity.visual.getObjectByName(boneName);
  if (!bone) {
    console.warn(`Socket bone "${boneName}" not found on asset "${characterEntity.meta.asset_name}".`);
    return null;
  }

  const mount = new THREE.Group();
  mount.position.set(offset[0], offset[1], offset[2]);
  mount.rotation.set(
    THREE.MathUtils.degToRad(rotationDeg[0]),
    THREE.MathUtils.degToRad(rotationDeg[1]),
    THREE.MathUtils.degToRad(rotationDeg[2])
  );
  mount.add(propObject3D);
  bone.add(mount);
  return mount;
}
```

---

## 5. Wiring Hitboxes & Rapier / Simple AABB Collisions from `.meta.json`

Because `bottom-center` assets have `y = 0` at the feet and `y = dimensions_m.y` at the top, `meta.collider.center_m` already includes the vertical half-height offset (`[0, height / 2, 0]`):

```javascript
import * as THREE from 'three';

/** Compute world-space AABB for an entity using its .meta.json collider definition. */
export function getEntityWorldBox(entity, outBox = new THREE.Box3()) {
  const [cx, cy, cz] = entity.collider.center_m;
  const [sx, sy, sz] = entity.collider.size_m;
  const center = new THREE.Vector3(
    entity.root.position.x + cx,
    entity.root.position.y + cy,
    entity.root.position.z + cz
  );
  const size = new THREE.Vector3(sx, sy, sz);
  return outBox.setFromCenterAndSize(center, size);
}
```

---

## 6. Static Pickups, Multi-Part Turrets & High-Count Crowd Scaling

* **Floating Collectibles / Static Props:** Apply lightweight hover + spin directly to `entity.visual` (keeping `entity.root` steady):
  ```javascript
  export function animatePickupVisual(visual, elapsedSeconds, baseHeight = 0.5) {
    visual.position.y = baseHeight + Math.sin(elapsedSeconds * 3.0) * 0.1;
    visual.rotation.y = elapsedSeconds * 2.2;
  }
  ```
* **Aimed Turrets / Gimballed Parts:** When gameplay code needs continuous mouse/target aiming independent of canned clips (e.g., a tank turret tracking the cursor), either rotate the turret bone directly (`const turretBone = tank.visual.getObjectByName('Turret'); turretBone.rotation.y = aimYaw;` *after* `animator.update(dt)`) or assemble two static `.glb`s (`tank_hull` + `tank_turret`).
* **100+ Simultaneous Crowd / RTS Squad Instances:** Up to `~50–80` independent `SkinnedMesh` + `AnimationMixer` instances run comfortably at 60 FPS in Three.js. Only if rendering `100–1,000+` simultaneous identical soldiers/zombies in one draw call (`THREE.InstancedMesh`), bake per-frame skinned vertex positions from the animated `.glb` at load time into a `THREE.DataTexture` (Vertex Animation Texture / VAT) and sample frame offsets in `material.onBeforeCompile`.
