"use strict";

// 文件、视图、图层… The bar holds the same commands as the buttons on the page,
// so a menu entry presses the button it stands for.
function createMenuBar(host, layers) {
  const $ = id => document.getElementById(id);
  const press = (id, label, keys) => ({label, keys, disabled: $(id).disabled, run: () => $(id).click()});
  const mac = /Mac|iPhone|iPad/.test(navigator.platform), command = key => (mac ? "⌘" : "Ctrl+") + key;
  const painting = () => Checker.view === "painting";
  const pick = (label, checked, run, keys) => ({label, checked, run, keys, radio: true});
  const toggle = (label, checked, run, keys, disabled) => ({label, checked, run, keys, disabled});

  const shelf = $("shelf"), aside = $("aside");
  const menus = {
    文件: () => [
      {label: "打开画稿…", keys: command("O"), disabled: $("open").disabled, run() { Checker.show("painting"); $("open").click(); }},
      ...painting() ? [
        press("reloadDrawing", "重新加载画稿"), null,
        press("openReference", "加载原图…"), null,
        press("splitPsd", "拆分成 PSD…"), press("export", "导出 PNG…")
      ] : [null, layers.command("saveLayer"), layers.command("saveView")],
      null, press("genSettings", "生图设置…")
    ],
    视图: () => [
      pick("拆分图层", !painting(), () => Checker.show("layers")),
      pick("绘画过程", painting(), () => Checker.show("painting")),
      null,
      ...painting() ? [
        press("plus", "放大", "+"), press("minus", "缩小", "-"), press("fit", "适应画布", "F"), press("zoom", "原尺寸显示", "1"), null,
        toggle("透明底纹", $("grid").getAttribute("aria-pressed") === "true", () => $("grid").click(), undefined, $("grid").disabled)
      ] : [
        ...["zoomIn", "zoomOut", "fit"].map(layers.command), null,
        ...["compare", "explode"].map(layers.command), null,
        {heading: "底色"}, ...["checker", "white", "dark"].map(layers.command)
      ],
      null, {heading: "界面"},
      ...[["跟随系统", null], ["浅色", "light"], ["深色", "dark"]].map(([label, value]) => pick(label, Checker.theme === value, () => { Checker.theme = value; }))
    ],
    图层: () => painting() ? [
      press("playDrawing", "播放绘画过程"), null,
      toggle("图层列表", !$("layerPanel").hidden, () => $("layerTab").click()),
      toggle("笔刷列表", !$("brushPanel").hidden, () => $("brushTab").click())
    ] : [
      ...["previous", "next"].map(layers.command), null,
      ...["solo", "toggle", "deselect"].map(layers.command), null,
      ...["all", "character"].map(layers.command)
    ],
    窗口: () => painting() ? [
      toggle("画稿", !shelf.hidden, () => { shelf.hidden = !shelf.hidden; }),
      toggle("右侧面板", !aside.hidden, () => $("info").click())
    ] : layers.panels(),
    说明: () => [
      {label: "快捷键", run: () => $("keysDialog").showModal()},
      {label: "关于", run: () => $("about").click()}
    ]
  };

  const buttons = Object.keys(menus).map(name => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = name;
    button.setAttribute("role", "menuitem");
    button.setAttribute("aria-haspopup", "menu");
    button.setAttribute("aria-expanded", "false");
    host.append(button);
    return button;
  });
  buttons.forEach((button, index) => {
    button.tabIndex = index ? -1 : 0;
    const beside = step => buttons[(index + step + buttons.length) % buttons.length];
    const show = () => Popup.open(button, menus[button.textContent](), {
      label: button.textContent,
      onSide(step) { beside(step).focus({preventScroll: true}); beside(step).click(); }
    });
    // Pressing the open menu's own title closes it, as the first press already did.
    let wasOpen = false;
    button.onpointerdown = () => { wasOpen = Popup.anchor === button; };
    button.onclick = () => { if (wasOpen) { wasOpen = false; Popup.close(true); } else show(); };
    button.onpointerenter = () => { if (buttons.includes(Popup.anchor) && Popup.anchor !== button) { wasOpen = false; show(); } };
    button.onkeydown = event => {
      if (event.key === "ArrowDown") show();
      else if (event.key === "ArrowRight" || event.key === "ArrowLeft") beside(event.key === "ArrowRight" ? 1 : -1).focus();
      else return;
      event.preventDefault(); event.stopPropagation();
    };
  });
}
