/* 閲覧の画面の配色と左ペインの幅を、描く前に決める。<head> で同期で読む classic なスクリプトである。
   配色は、http ではポートを区別しない cookie に、file:// では localStorage に置く。
   サーバーは起動ごとにポートが変わるためである。配色を読めない場合は "auto"（OS の設定に従う）にする。
   書き換えるのは <html> の data-theme と、専用のスタイルシートの :root の --browse-nav-width だけである。 */
(function () {
  "use strict";
  var KEY = "info-hive-browse-theme";
  var VALUES = { auto: true, light: true, dark: true };
  var isHttp = location.protocol === "http:" || location.protocol === "https:";

  function readCookie() {
    try {
      var parts = document.cookie ? document.cookie.split(";") : [];
      for (var i = 0; i < parts.length; i++) {
        var kv = parts[i].replace(/^\s+/, "").split("=");
        if (kv[0] === KEY) { return kv[1] || ""; }
      }
    } catch (e) { /* cookie を読めない */ }
    return "";
  }

  function readStorage() {
    try { return window.localStorage.getItem(KEY) || ""; } catch (e) { return ""; }
  }

  function read() {
    var v = isHttp ? readCookie() : readStorage();
    return Object.prototype.hasOwnProperty.call(VALUES, v) ? v : "auto";
  }

  function save(value) {
    if (!Object.prototype.hasOwnProperty.call(VALUES, value)) { value = "auto"; }
    try {
      if (isHttp) {
        document.cookie = KEY + "=" + value + "; Path=/; Max-Age=31536000; SameSite=Strict";
      } else {
        window.localStorage.setItem(KEY, value);
      }
    } catch (e) { /* 保存できなくても、今のページの配色は変える */ }
    apply(value);
  }

  function apply(value) {
    document.documentElement.setAttribute("data-theme", value);
  }

  apply(read());
  window.__browseTheme = { read: read, save: save, values: ["auto", "light", "dark"] };
})();

(function () {
  "use strict";
  var root = document.documentElement.getAttribute("data-root");
  if (root === null || !document.adoptedStyleSheets || !window.CSSStyleSheet ||
      !CSSStyleSheet.prototype.replaceSync || !window.PointerEvent || !window.ResizeObserver) { return; }

  var isFile = location.protocol === "file:";
  var key = "info-hive-browse-nav-width";
  // Firefox の file:// の sessionStorage は記事に移ると読めない。localStorage は書き出し先で分ける。
  if (isFile) { key += ":" + new URL(root || "./", location.href).pathname; }
  function storage() { return isFile ? window.localStorage : window.sessionStorage; }
  function read() {
    try {
      var saved = Number(storage().getItem(key));
      if (Number.isSafeInteger(saved) && saved > 0) { return saved; }
    } catch (e) { /* 保存領域を使えなくても幅は変えられる */ }
    return null;
  }
  function save(width) {
    try { storage().setItem(key, String(width)); }
    catch (e) { /* 今のページでは選んだ幅を使う */ }
  }

  // セレクターとプロパティを固定し、要素の style 属性には書かない。
  var sheet = new CSSStyleSheet();
  sheet.replaceSync(":root {}");
  document.adoptedStyleSheets = document.adoptedStyleSheets.concat(sheet);
  var rule = sheet.cssRules[0];
  function apply(width) {
    if (Number.isSafeInteger(width) && width > 0) {
      rule.style.setProperty("--browse-nav-width", width + "px");
    } else {
      rule.style.removeProperty("--browse-nav-width");
    }
  }

  apply(read());
  window.__browsePane = { read: read, save: save, apply: apply };
})();
