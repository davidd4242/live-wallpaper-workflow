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
    pan: "按住拖动画布，滚动滚轮缩放。",
    select: "点击画面中的笔画，右侧会定位到它所在的图层。",
    feedback: "按住拖出一个框，复制框内画面作为反馈。"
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
  if (Checker.project) document.title = Checker.project.title + " - 分层检查台";
  Checker.start();
})();
