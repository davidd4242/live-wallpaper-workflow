"use strict";

// Last script on the page: every part exists, so the first view can open.
(() => {
  const host = document.getElementById("layersView");
  const view = createLayersView(host, Checker.project, {
    openDrawing(id) {
      Checker.show("painting");
      StudioExamples.openById(id, {play: true});
    }
  });
  // Studio marks its current tool on the stage; the options bar names it.
  const stage = document.getElementById("stage"), toolHints = {
    pan: "撳住拖動畫布，碌滾輪放大縮小。",
    select: "撳畫面上面嘅筆畫，右邊會搵返佢喺邊一層。",
    feedback: "撳住拉一個框，複製嗰忽畫面做回饋。"
  };
  function nameTool() {
    const button = document.querySelector(`#canvasTools [data-tool="${stage.dataset.tool}"]`);
    if (!button) return;
    document.getElementById("toolName").replaceChildren(button.querySelector("svg").cloneNode(true), button.getAttribute("aria-label"));
    document.getElementById("toolHint").textContent = toolHints[stage.dataset.tool] ?? "";
  }
  new MutationObserver(nameTool).observe(stage, {attributes: true, attributeFilter: ["data-tool"]});
  nameTool();

  document.querySelectorAll(".segments,.side-tabs,.pb-rates,.lv-made,.wb-rail,#canvasTools").forEach(Motion.glide);
  createMenuBar(document.getElementById("menus"), view);
  for (const id of ["ratio", "psdDepth", "psdSize", "psdShape"]) Popup.selector(document.getElementById(id));
  Checker.onKey("layers", view.key);
  Checker.onShow("layers", view.resize);
  Checker.onShow("painting", StudioExamples.openFirst);
  if (Checker.project) document.title = Checker.project.title + "－分層檢查台";
  Checker.start();
})();
