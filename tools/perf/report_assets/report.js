(() => {
  "use strict";
  const dictionary = JSON.parse(document.getElementById("report-translations").textContent);
  const originals = new WeakMap();
  const localizedContent = document.getElementById("report-content");
  const originalContent = document.getElementById("report-original-content");
  const serverLocalized = localizedContent && originalContent
    ? JSON.parse(originalContent.textContent) : null;
  const initialLocalizedContent = serverLocalized ? localizedContent.innerHTML : null;
  const initialLocalizedTitle = serverLocalized ? document.title : null;
  const eligible = "h1,h2,h3,h4,p,div,strong,summary,dt,dd,li,th,td,span,small,a,button,text,figcaption,title";
  function revealEvidence() {
    let id;
    try { id = decodeURIComponent(location.hash.slice(1)); } catch (_) { return; }
    const target = document.getElementById(id);
    if (!target || !target.closest(".matrix-report,.assessment-card")) return;
    for (let node = target; node; node = node.parentElement) {
      if (node.tagName === "DETAILS") node.open = true;
    }
    target.scrollIntoView({ block: "start" });
  }
  function translate(value, lang) {
    if (lang === "en") return value;
    const trimmed = value.trim();
    if (dictionary[trimmed]) return value.replace(trimmed, dictionary[trimmed]);
    if (trimmed.includes(": ")) {
      const split = trimmed.lastIndexOf(": ");
      const suffix = trimmed.slice(split + 2);
      if (dictionary[suffix]) return value.replace(trimmed, trimmed.slice(0, split + 2) + dictionary[suffix]);
    }
    for (const prefix of ["Execution or measurement is not verified for ",
      "Delivery policy is not verified for ", "Strict comparison eligibility is unverified for "]) {
      if (trimmed.startsWith(prefix) && dictionary[prefix.trim()])
        return value.replace(trimmed, dictionary[prefix.trim()] + " " + trimmed.slice(prefix.length));
    }
    if (trimmed.includes(" | ")) {
      const parts = trimmed.split(" | ");
      const translated = parts.map(part => {
        if (dictionary[part]) return dictionary[part];
        for (const [prefix, zh] of [
          ["Different or missing measurement contract ", "测量契约字段不同或缺失："],
          ["Different Cocos measurement contract ", "Cocos 测量契约字段不同："],
          ["Different or missing ", "字段不同或缺失："],
          ["Missing initial environment ", "初始环境字段缺失："],
          ["Excluded or unreadable runs: ", "排除或无法读取的运行："],
          ["Planned cases without evidence: ", "缺少证据的计划用例："]]) {
          if (part.startsWith(prefix)) return zh + part.slice(prefix.length);
        }
        return part;
      });
      if (translated.some((part, index) => part !== parts[index]))
        return value.replace(trimmed, translated.join(" ｜ "));
    }
    if (/^\d+ excluded \/ unavailable$/.test(trimmed))
      return trimmed.replace("excluded / unavailable", "次排除 / 不可用");
    // Units and technical field names remain verbatim; only known UI suffixes
    // are translated, never arbitrary run IDs or raw JSON.
    for (const suffix of [" delta vs baseline", " (bytes)", " (%)", " (count)", " (MiB)"]) {
      if (trimmed.endsWith(suffix)) {
        const stem = trimmed.slice(0, -suffix.length);
        if (dictionary[stem]) return dictionary[stem] + (suffix === " delta vs baseline" ? " 相对基线差值" : suffix);
      }
    }
    if (/^(IOS|COCOS)( \/ (IOS|COCOS))* SDK Performance Report$/.test(trimmed))
      return trimmed.replace("SDK Performance Report", dictionary["SDK Performance Report"]);
    return value;
  }
  function setLanguage(lang) {
    document.documentElement.lang = lang;
    document.querySelectorAll("[data-lang]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.lang === lang)));
    if (serverLocalized) {
      localizedContent.innerHTML = lang === "zh" ? initialLocalizedContent : serverLocalized.content;
      document.title = lang === "zh" ? initialLocalizedTitle : serverLocalized.title;
    } else {
      const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      const nodes = [];
      while (walker.nextNode()) nodes.push(walker.currentNode);
      for (const node of nodes) {
        const parent = node.parentElement;
        if (!parent || parent.closest("pre,code,script,style,.language-switch,[data-no-i18n]") || !parent.matches(eligible)) continue;
        if (!originals.has(node)) originals.set(node, node.nodeValue);
        node.nodeValue = translate(originals.get(node), lang);
      }
      if (!originals.has(document.querySelector("title"))) originals.set(document.querySelector("title"), document.title);
      document.title = translate(originals.get(document.querySelector("title")), lang);
    }
    document.querySelectorAll("[data-review-en][data-review-zh]").forEach(el => {
      el.textContent = lang === "zh" ? el.dataset.reviewZh : el.dataset.reviewEn;
    });
    document.querySelectorAll(".scroll").forEach(el => {
      el.setAttribute("tabindex", "0"); el.setAttribute("role", "region");
      el.setAttribute("aria-label", lang === "zh" ? "可横向滚动的数据表" : "Scrollable data table");
    });
    if (location.hash) revealEvidence();
  }
  window.addEventListener("hashchange", revealEvidence);
  document.addEventListener("click", event => {
    const link = event.target.closest(".matrix-report a[href^='#'],.assessment-card a[href^='#']");
    if (link && link.hash === location.hash) revealEvidence();
  });
  document.querySelectorAll("[data-lang]").forEach(button => button.addEventListener("click", () => setLanguage(button.dataset.lang)));
  setLanguage(document.documentElement.lang === "zh" ? "zh" : "en");
})();
