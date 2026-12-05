mergeInto(LibraryManager.library, {
  VKStudio_Init: function (goNamePtr) {
    var goName = UTF8ToString(goNamePtr);
    var state = {
      ready: true,
      isOpen: false,
      goName: goName,
      assets: null,
      telemetry: null,
      exportedOverrideJson: "",
      lastUpdateTs: Date.now()
    };

    function dispatch(method, payload) {
      var str = typeof payload === "string" ? payload : JSON.stringify(payload || {});
      try {
        SendMessage(state.goName, method, str);
        return true;
      } catch (e) {
        console.error("[ModelStudio] SendMessage failed:", method, e);
        return false;
      }
    }

    window.__vkStudioState = state;
    window.ModelStudio = {
      isReady: function () { return state.ready; },
      isOpen: function () { return state.isOpen; },
      open: function (modelId, weaponId) {
        return dispatch("JsOpen", { modelId: modelId || "", weaponId: weaponId || "" });
      },
      close: function () {
        return dispatch("JsClose", {});
      },
      load: function (modelId, weaponId) {
        return dispatch("JsLoad", { modelId: modelId || "", weaponId: weaponId || "" });
      },
      equipWeapon: function (weaponId) {
        return dispatch("JsEquipWeapon", { weaponId: weaponId || "" });
      },
      setState: function (opts) {
        return dispatch("JsSetState", opts || {});
      },
      setCamera: function (opts) {
        return dispatch("JsSetCamera", opts || {});
      },
      setCameraPreset: function (preset) {
        return dispatch("JsSetCameraPreset", preset || "threequarter");
      },
      setOptions: function (opts) {
        return dispatch("JsSetOptions", opts || {});
      },
      pulse: function (kind) {
        return dispatch("JsPulse", kind || "fire");
      },
      stepFrames: function (count) {
        return dispatch("JsStepFrames", String(count || 1));
      },
      applyOverride: function (overrideObj) {
        return dispatch("JsApplyOverride", overrideObj || {});
      },
      resetOverride: function () {
        return dispatch("JsResetOverride", {});
      },
      refreshTelemetry: function () {
        dispatch("JsRefreshTelemetry", {});
        return state.telemetry;
      },
      getAssets: function () {
        return state.assets;
      },
      getTelemetry: function () {
        return state.telemetry;
      },
      getExportedOverrideJson: function () {
        return state.exportedOverrideJson;
      },
      getLastUpdateTs: function () {
        return state.lastUpdateTs;
      }
    };
  },

  VKStudio_SetOpenState: function (isOpen) {
    if (window.__vkStudioState) {
      window.__vkStudioState.isOpen = !!isOpen;
      window.__vkStudioState.lastUpdateTs = Date.now();
    }
  },

  VKStudio_PushAssetsJson: function (jsonPtr) {
    if (!window.__vkStudioState) return;
    try {
      window.__vkStudioState.assets = JSON.parse(UTF8ToString(jsonPtr));
      window.__vkStudioState.lastUpdateTs = Date.now();
    } catch (e) {
      console.warn("[ModelStudio] Failed to parse assets JSON", e);
    }
  },

  VKStudio_PushTelemetryJson: function (jsonPtr) {
    if (!window.__vkStudioState) return;
    try {
      window.__vkStudioState.telemetry = JSON.parse(UTF8ToString(jsonPtr));
      window.__vkStudioState.lastUpdateTs = Date.now();
    } catch (e) {
      console.warn("[ModelStudio] Failed to parse telemetry JSON", e);
    }
  },

  VKStudio_PushExportedOverrideJson: function (jsonPtr) {
    if (!window.__vkStudioState) return;
    window.__vkStudioState.exportedOverrideJson = UTF8ToString(jsonPtr);
    window.__vkStudioState.lastUpdateTs = Date.now();
  },

  VKStudio_GetUrlSearch: function () {
    var s = (typeof window !== "undefined" && window.location && window.location.search)
      ? window.location.search
      : "";
    var len = lengthBytesUTF8(s) + 1;
    var buf = _malloc(len);
    stringToUTF8(s, buf, len);
    return buf;
  }
});
