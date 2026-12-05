using System.Collections.Generic;
using UnityEngine;

namespace Vishwakarma.Studio
{
    /// <summary>
    /// Project-agnostic bridge connecting any Unity project's model catalog, weapon prefabs,
    /// and runtime animation system to <see cref="StudioController"/>.
    /// </summary>
    public interface IStudioAssetProvider
    {
        string ProjectDisplayName { get; }

        IReadOnlyList<StudioAssetInfo> GetModels();

        IReadOnlyList<StudioAssetInfo> GetWeapons();

        /// <summary>
        /// Spawns <paramref name="modelId"/> under <paramref name="stageParent"/> at local origin
        /// using the exact same pipeline as live gameplay (materials, shaders, rig, animator).
        /// </summary>
        StudioSpawnedSubject SpawnModel(string modelId, string weaponId, Transform stageParent);

        /// <summary>
        /// Equips or swaps a weapon on an already-spawned subject (pass null/empty to unequip).
        /// </summary>
        void EquipWeapon(StudioSpawnedSubject subject, string weaponId);

        /// <summary>
        /// Advances the spawned subject's animation/IK by <paramref name="dt"/> seconds using the
        /// exact same runtime animator / weapon IK driver used in gameplay.
        /// </summary>
        void TickSubject(StudioSpawnedSubject subject, StudioPlaybackState playback, float dt);

        /// <summary>
        /// Applies live transform, weapon hold, grip, and IK overrides directly to the spawned subject
        /// for instant zero-rebuild visual iteration.
        /// </summary>
        void ApplyLiveOverride(StudioSpawnedSubject subject, StudioLiveOverride liveOverride);

        /// <summary>
        /// Reads the subject's current transform, weapon hold, grip, and IK values into a live override struct.
        /// </summary>
        StudioLiveOverride CaptureCurrentOverride(StudioSpawnedSubject subject);

        /// <summary>
        /// Exports a project-native JSON override document (e.g. a ModelOverrideSpecJson file)
        /// ready to paste/commit into <c>Resources/Overrides/</c>.
        /// </summary>
        string ExportOverrideJson(StudioSpawnedSubject subject, StudioLiveOverride liveOverride);

        /// <summary>
        /// Optional hook invoked when entering or exiting Studio mode so the host game can pause
        /// its own camera/HUD/stage and restore them on close.
        /// </summary>
        void OnStudioVisibilityChanged(bool isOpen);
    }
}
