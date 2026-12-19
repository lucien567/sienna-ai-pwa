export { default as MarkdownIt } from "markdown-it";
export { default as taskLists } from "markdown-it-task-lists";
import highlighter from "highlight.js/lib/core";
import javascript from "highlight.js/lib/languages/javascript";
import typescript from "highlight.js/lib/languages/typescript";
import python from "highlight.js/lib/languages/python";
import json from "highlight.js/lib/languages/json";

highlighter.registerLanguage("javascript", javascript);
highlighter.registerLanguage("typescript", typescript);
highlighter.registerLanguage("python", python);
highlighter.registerLanguage("json", json);
highlighter.registerAliases("jsx", { languageName: "javascript" });
export { highlighter };
