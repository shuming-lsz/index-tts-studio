(() => {
  const preferenceKey = "indextts.display-theme";
  const voicePreferenceKey = "indextts.last-voice-preset";
  window.indexTTSVoicePreference = {
    read() {
      try {
        return localStorage.getItem(voicePreferenceKey) ?? "";
      } catch {
        return "";
      }
    },
    write(name) {
      try {
        if (name) localStorage.setItem(voicePreferenceKey, name);
      } catch {
        // Presets can still be selected without browser storage.
      }
      return [];
    },
  };
  const url = new URL(location.href);
  try {
    const requestedTheme = url.searchParams.get("__theme");
    const savedTheme = localStorage.getItem(preferenceKey);
    if (["light", "dark"].includes(requestedTheme)) {
      if (savedTheme !== requestedTheme) localStorage.setItem(preferenceKey, requestedTheme);
    } else if (requestedTheme === "system") {
      localStorage.removeItem(preferenceKey);
    } else if (!requestedTheme && ["light", "dark"].includes(savedTheme)) {
      url.searchParams.set("__theme", savedTheme);
      location.replace(url.href);
      return;
    }
  } catch {
    // Gradio's URL-based display setting is still available without storage.
  }

  const translations = new Map([
    ["☀︎ Light", "浅色"],
    ["⏾ Dark", "深色"],
    ["🖥︎ System", "跟随系统"],
    ["Progressive Web App is not enabled for this app. To enable it, start your Gradio app with",
      "当前应用未启用渐进式 Web 应用。若需启用，请在启动 Gradio 应用时使用"],
    ["You can install this app as a Progressive Web App on your device. Visit",
      "你可以将此应用安装为设备上的渐进式 Web 应用。请访问"],
    ["and click the install button in the URL address bar of your browser.", "，然后点击浏览器地址栏里的安装按钮。"],
    ["Screen Studio", "屏幕录制"],
    ["beta", "测试版"],
    ["Screen Studio allows you to record your screen and generates a video of your app with automatically adding zoom in and zoom out effects as well as trimming the video to remove the prediction time.",
      "录制应用操作，并自动为视频添加缩放效果、剪掉等待生成的片段。"],
    ["Start recording by clicking the", "点击下方的"],
    ["Start Recording", "开始录制"],
    ["button below and then sharing the current browser tab of your Gradio demo. Use your app as you would normally to generate a prediction.",
      "，在浏览器中共享当前标签页，然后照常操作应用并生成语音。"],
    ["Stop recording by clicking the", "录制完成后，点击页面底部的"],
    ["Stop Recording", "停止录制"],
    ["button in the footer of the demo.", "。"],
    ["Include automatic zoom in/out", "自动添加缩放效果"],
    ["Include automatic video trimming", "自动剪掉等待片段"],
    ["Language", "语言"],
    [".", "。"],
  ]);

  const originalText = new WeakMap();
  function localize(container, chinese) {
    const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const original = originalText.get(node) ?? node.textContent;
      const translation = translations.get(original.trim().replace(/\s+/g, " "));
      if (translation === undefined) continue;
      originalText.set(node, original);
      const value = chinese ? translation : original;
      if (node.textContent !== value) node.textContent = value;
    }
  }

  document.addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    // Gradio builds this input dynamically. Set a valid accept list before
    // its native file picker opens, including extensions with missing MIME mappings.
    if (target.matches(":is(#prompt_audio_compact, #studio-emotion-audio, #studio-preview-reference) input[type=file]")) {
      target.accept = "__STUDIO_AUDIO_ACCEPT__";
    }
    const readerButton = target.closest("#studio-manual-button, #studio-models-button");
    if (readerButton) {
      const dialog = document.getElementById(readerButton.id.replace("-button", "-dialog"));
      if (dialog && !dialog.open) dialog.showModal();
    }
    if (target.closest("#studio-settings-button")) {
      // The stock footer is hidden by CSS, but its Settings button still opens
      // the Gradio theme/language dialog. Keep using it so the dialog stays in sync.
      document.querySelector("gradio-app footer button.settings")?.click();
    }
    const themeButton = target.closest(".theme-buttons .theme-button");
    if (!themeButton?.dataset.studioTheme) return;
    try {
      if (themeButton.dataset.studioTheme === "system") {
        localStorage.removeItem(preferenceKey);
      } else {
        localStorage.setItem(preferenceKey, themeButton.dataset.studioTheme);
      }
    } catch {
      // The original settings button will handle the change.
    }
  }, true);

  // Keyboard events in the reader frame do not bubble to the enclosing dialog.
  document.addEventListener("close", (event) => {
    if (event.target.id === "studio-models-dialog") {
      document.getElementById("studio-refresh-design")?.click();
    }
  }, true);

  document.addEventListener("load", (event) => {
    const frame = event.target;
    if (!(frame instanceof HTMLIFrameElement) || !frame.matches(".studio-reader-dialog iframe")) return;
    if (frame.matches("#studio-models-dialog iframe")) reportUiTheme();
    frame.contentDocument?.addEventListener("keydown", (key) => {
      if (key.key === "Escape") frame.closest("dialog")?.close();
    });
  }, true);

  function collapseExtraSettings(panel, chinese) {
    const recording = panel.querySelector(".record-button")?.closest(".banner-wrap");
    const pwa = recording?.previousElementSibling;
    if (!pwa?.classList.contains("banner-wrap")) return;

    let more = panel.querySelector(".studio-more-settings");
    if (!more) {
      more = document.createElement("details");
      more.className = "studio-more-settings";
      more.append(document.createElement("summary"));
      pwa.classList.add("studio-extra-setting");
      recording.classList.add("studio-extra-setting");
      panel.insertBefore(more, pwa);
    }
    more.firstElementChild.textContent = chinese ? "更多设置" : "More settings";
  }

  function connectSettings() {
    const app = document.querySelector("gradio-app");
    if (!app) return;

    let activePanel;
    let activeLocale;
    function syncSettings() {
      const locale = document.documentElement.lang;
      const chinese = /^zh(?:-|$)/i.test(locale);
      const themeOptions = app.querySelector(".theme-buttons");
      const panel = themeOptions?.closest(".api-docs-wrap")
        ?? app.querySelector(".api-docs-wrap:has(.record-button)");
      const stopRecording = app.querySelector("footer button.record");
      if (stopRecording) {
        localize(stopRecording, chinese);
        stopRecording.querySelector("img[alt]:not([alt=''])")?.setAttribute("alt", "");
      }
      if (panel === activePanel && locale === activeLocale) return;
      activePanel = panel;
      activeLocale = locale;
      if (!panel) return;

      localize(panel, chinese);
      collapseExtraSettings(panel, chinese);
      const themeNames = ["light", "dark", "system"];
      themeOptions?.querySelectorAll(".theme-button").forEach((option, index) => {
        option.dataset.studioTheme = themeNames[index];
        option.querySelector("button")?.setAttribute("aria-pressed", option.classList.contains("current-theme"));
      });
      panel.querySelector(".banner-wrap > button")?.setAttribute("aria-label", chinese ? "关闭设置" : "Close settings");
      panel.querySelector("input[role='listbox']")?.setAttribute("aria-label", chinese ? "语言" : "Language");
      panel.querySelector(".record-button img")?.setAttribute("alt", "");
    }
    new MutationObserver(syncSettings).observe(app, { childList: true, subtree: true });
    new MutationObserver(syncSettings).observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["lang"],
    });
    syncSettings();
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", connectSettings, { once: true });
  } else {
    connectSettings();
  }

  // Gradio computes a Dropdown option list position only when it opens. Its fixed-
  // position list then stays at the old viewport coordinates while the page scrolls.
  // Keep an open list anchored to its input. A light poll also covers scrolls that
  // do not dispatch a scroll event on the window in some embedded browsers.
  function anchorOpenDropdowns() {
    document.querySelectorAll('input[role="listbox"][aria-expanded="true"]').forEach((input) => {
      const block = input.closest(".block");
      const list = block?.querySelector("ul.options");
      if (!list) return;
      const rect = input.getBoundingClientRect();
      const style = list.style;
      if (style.bottom && style.bottom !== "auto") {
        const next = Math.max(0, window.innerHeight - rect.top + 10) + "px";
        if (style.bottom !== next) style.bottom = next;
      } else if (style.top && style.top !== "auto") {
        const next = Math.round(rect.bottom + 10) + "px";
        if (style.top !== next) style.top = next;
      }
    });
  }
  setInterval(anchorOpenDropdowns, 100);

  // The API admin page is embedded in an iframe. Let the iframe grow to its content
  // height so the only scrollbar is the main page scrollbar (no inner scroll residue).
  function fitApiAdminFrames() {
    document.querySelectorAll("iframe.studio-api-admin-frame").forEach((frame) => {
      try {
        const doc = frame.contentDocument;
        if (!doc) return;
        const height = Math.max(doc.documentElement?.scrollHeight || 0, doc.body?.scrollHeight || 0);
        if (height > 0) {
          const next = height + "px";
          if (frame.style.height !== next) frame.style.height = next;
        }
      } catch (err) {
        // Cross-origin iframe or detached document: keep the CSS fallback height.
      }
    });
  }
  setInterval(fitApiAdminFrames, 500);

  // Persist the actually displayed light/dark theme so the native launcher splash can match it.
  let lastReportedUiTheme = null;
  function reportUiTheme() {
    if (!document.body) return;
    const theme = document.body.classList.contains("dark") ? "dark" : "light";
    const modelsPage = document.querySelector("#studio-models-dialog iframe")?.contentDocument?.documentElement;
    if (modelsPage && modelsPage.dataset.studioTheme !== theme) modelsPage.dataset.studioTheme = theme;
    if (theme === lastReportedUiTheme) return;
    lastReportedUiTheme = theme;
    try {
      const form = new FormData();
      form.append("theme", theme);
      fetch("/api/v1/ui-theme", { method: "POST", body: form }).catch(() => {});
    } catch (error) {
      // Standalone preview pages may not have the Studio API routes.
    }
  }
  function startUiThemeReporting() {
    reportUiTheme();
    new MutationObserver(reportUiTheme).observe(document.body, {
      attributes: true,
      attributeFilter: ["class"],
    });
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", startUiThemeReporting, { once: true });
  } else {
    startUiThemeReporting();
  }
})();
