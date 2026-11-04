"""Pages for the approval application: HTML only, no script, no external resource.

Everything that comes from an agent, a message or a ledger record goes through html.escape. The pages read the
receipt ledger (read only) to show what happened in plain words next to the receipt number that proves it. Nothing
in this module can approve, deny or run a call.
"""
from __future__ import annotations

import html
import json
from decimal import Decimal
from typing import Any, Iterable, Mapping, Optional

from ..timeutil import parse_ts

esc = html.escape

CSS = """
:root{color-scheme:light dark;
--bg:#f1f4f7;--panel:#ffffff;--surface-subtle:#eaeff4;--ink:#1c2b33;--muted:#465a69;--line:#d4dce3;--control-line:#7c8798;
--accent:#0064e0;--accent-hover:#0050b3;--accent-ink:#ffffff;--info-bg:#e8f1fd;--mark-bg:#cce0fa;--brand-mid:#0082fb;--brand-end:#a33bc2;
--ok:#0b6b3a;--ok-bg:#dff5e8;--hold:#8a4b00;--hold-bg:#fff0d4;--bad:#a4161a;--bad-bg:#fde3e3;--read:#374151;--read-bg:#e8ebf0;
--space-1:.25rem;--space-2:.5rem;--space-3:.75rem;--space-4:1rem;--space-5:1.5rem;--space-6:2rem;
--text-meta:.8125rem;--text-ui:.875rem;--text-body:1rem;--text-section:1.25rem;--text-page:1.75rem;--text-amount:2rem;
--radius-control:8px;--radius-card:12px;--radius-badge:999px;--content-max:75rem;--side:22rem;--header-h:8.75rem;
--font-sans:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--font-mono:ui-monospace,SFMono-Regular,Consolas,monospace}
@media (prefers-color-scheme:dark){:root{--bg:#0e1116;--panel:#171b22;--surface-subtle:#1d232d;--ink:#e8ecf2;--muted:#a3adbd;--line:#2c3441;
--control-line:#768399;--accent:#4d9bff;--accent-hover:#8cbcff;--accent-ink:#0b1020;--info-bg:#10243f;--mark-bg:#1d3d6b;--brand-mid:#3d9bff;--brand-end:#c77ddb;
--ok:#7fe0a8;--ok-bg:#12331f;--hold:#ffc66b;--hold-bg:#3a2a0a;--bad:#ff9a9d;--bad-bg:#3b1416;--read:#c4cbd6;--read-bg:#252b36}}
*{box-sizing:border-box}
html{font-size:100%}
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font-sans);font-size:var(--text-body);line-height:1.5}
a{color:var(--accent);text-underline-offset:.15em}
a:hover{color:var(--accent-hover)}
a:focus-visible,button:focus-visible,input:focus-visible,summary:focus-visible,.scroll:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
.skip{position:absolute;left:-999px;top:0;background:var(--accent);color:var(--accent-ink);padding:var(--space-2) var(--space-4);z-index:10}
.skip:focus{left:0}
.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
header.site{background:var(--panel);border-bottom:1px solid var(--line)}
header.site::before{content:"";display:block;height:4px;background:linear-gradient(90deg,var(--accent),var(--brand-mid) 50%,var(--brand-end))}
.wrap{max-width:var(--content-max);margin:0 auto;padding:0 var(--space-4)}
.bar{display:flex;flex-wrap:wrap;align-items:center;gap:0 var(--space-5);padding:var(--space-1) 0}
.brand{color:var(--accent);font-weight:750;font-size:1.125rem;letter-spacing:-.03em;margin-right:auto}
nav ul{list-style:none;display:flex;flex-wrap:wrap;gap:var(--space-1);margin:0;padding:0}
nav a{display:inline-block;padding:var(--space-2) var(--space-3);min-height:2.75rem;line-height:1.75rem;border-radius:var(--radius-control);text-decoration:none;color:var(--ink);font-size:var(--text-ui);font-weight:500}
nav a:hover{background:var(--surface-subtle);color:var(--ink)}
nav a[aria-current=page]{background:var(--info-bg);color:var(--accent);font-weight:600}
.mode,.chips{font-size:var(--text-meta);line-height:1.25rem}
.mode{margin:0;padding:var(--space-1) 0;border-top:1px solid var(--line)}
.mode .wrap{display:block}
.mode strong{display:inline-block;padding:0 var(--space-2);border-radius:var(--radius-badge);margin-right:var(--space-2);border:1px solid currentColor;letter-spacing:.03em}
.mode.test-double{background:var(--hold-bg);color:var(--hold)}
.mode.live{background:var(--ok-bg);color:var(--ok)}
.mode.saved{background:var(--info-bg);color:var(--accent)}
.mode.test{background:var(--read-bg);color:var(--read)}
.ctx{border-top:1px solid var(--line)}
.chips{list-style:none;margin:0;padding:var(--space-1) 0;display:flex;flex-wrap:wrap;gap:var(--space-1) var(--space-2)}
.chip{border:1px solid var(--line);background:var(--surface-subtle);border-radius:var(--radius-badge);padding:0 var(--space-2);overflow-wrap:break-word;min-width:0}
.chip-k{font-weight:700;letter-spacing:.04em;margin-right:var(--space-1);color:var(--muted)}
main{padding:var(--space-4) 0 var(--space-6)}
h1{font-size:var(--text-page);line-height:2.25rem;font-weight:650;letter-spacing:-.01em;margin:0 0 var(--space-4)}
h2{font-size:var(--text-section);line-height:1.75rem;font-weight:600;margin:0 0 var(--space-3)}
h3{font-size:var(--text-body);line-height:1.5rem;font-weight:600;margin:0 0 var(--space-1)}
p{margin:0 0 var(--space-3)}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius-card);padding:var(--space-5);margin:0 0 var(--space-5)}
.panel>:last-child{margin-bottom:0}
.grid{display:grid;gap:0 var(--space-5);grid-template-columns:minmax(0,1fr)}
@media (min-width:56rem){.grid.two{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}}
.muted{color:var(--muted)}
.meta{font-size:var(--text-meta);line-height:1.25rem;color:var(--muted)}
.crumb{display:flex;flex-wrap:wrap;gap:var(--space-1) var(--space-4);font-size:var(--text-ui);margin:calc(-1 * var(--space-3)) 0 var(--space-4)}
.mono{font-family:var(--font-mono);font-size:.9375em;overflow-wrap:break-word}
.nowrap{white-space:nowrap}
table,.meter,.amount,.num,.big,dl.facts dd,.payline{font-variant-numeric:tabular-nums}
pre{background:var(--surface-subtle);padding:var(--space-3);overflow:auto;border-radius:var(--radius-control);margin:var(--space-2) 0;font-size:var(--text-ui)}
.badge{display:inline-block;font-weight:600;font-size:var(--text-meta);line-height:1.25rem;padding:.125rem .625rem;border-radius:var(--radius-badge);border:1px solid currentColor;white-space:nowrap;vertical-align:.1em}
.b-allowed,.b-done,.b-measured{color:var(--ok);background:var(--ok-bg)}
.b-held,.b-notevidence{color:var(--hold);background:var(--hold-bg)}
.b-refused,.b-persondenied,.b-failed{color:var(--bad);background:var(--bad-bg)}
.b-read{color:var(--read);background:var(--read-bg);border-color:transparent}
.b-approved{color:var(--accent);background:var(--info-bg)}
.timeline{list-style:none;margin:0;padding:0}
.timeline li{display:grid;grid-template-columns:10.5rem minmax(0,1fr);gap:var(--space-1) var(--space-4);padding:var(--space-3) 0;border-top:1px solid var(--line)}
.timeline li:first-child{border-top:0}
.timeline li>.badge{align-self:start;justify-self:start}
.timeline .when{grid-column:2;font-size:var(--text-meta);line-height:1.25rem}
.session{margin:0 0 var(--space-5)}
.session:last-child{margin-bottom:0}
.session>h3{display:flex;flex-wrap:wrap;gap:var(--space-1) var(--space-3);align-items:baseline;padding-bottom:var(--space-2);border-bottom:1px solid var(--line);margin-bottom:0}
.meter{margin:0 0 var(--space-4)}
.meter .track{height:.5rem;border-radius:var(--radius-badge);background:var(--surface-subtle);border:1px solid var(--line);overflow:hidden;margin-top:var(--space-1)}
.meter .fill{height:100%;background:var(--accent)}
.meter .fill.high{background:var(--hold)}
.meter .fill.full{background:var(--bad)}
.meter .label{display:flex;flex-wrap:wrap;justify-content:space-between;gap:0 var(--space-4);font-size:var(--text-ui)}
dl.facts{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:var(--space-2) var(--space-5);margin:var(--space-3) 0}
dl.facts dt{color:var(--muted);font-size:var(--text-ui);line-height:1.5rem}
dl.facts dd{margin:0;overflow-wrap:break-word;min-width:0}
button,.button{font-family:inherit;font-size:var(--text-ui);font-weight:600;line-height:1.25rem;min-height:2.75rem;padding:.625rem var(--space-5);border-radius:var(--radius-badge);border:1px solid var(--accent);background:var(--accent);color:var(--accent-ink);cursor:pointer}
button:hover,a.button:hover{background:var(--accent-hover);border-color:var(--accent-hover);color:var(--accent-ink)}
a.button{display:inline-flex;align-items:center;justify-content:center;text-decoration:none;color:var(--accent-ink)}
button.secondary,.button.secondary{background:var(--panel);color:var(--accent);border-color:var(--control-line)}
a.button.secondary{color:var(--accent)}
button.secondary:hover,a.button.secondary:hover{background:var(--surface-subtle);color:var(--accent);border-color:var(--accent)}
button.danger{background:var(--panel);border-color:var(--bad);color:var(--bad)}
button.danger:hover{background:var(--bad-bg);color:var(--bad);border-color:var(--bad)}
button:disabled,button:disabled:hover{background:transparent;border-color:var(--line);color:var(--muted);cursor:not-allowed}
.btnrow{display:flex;flex-wrap:wrap;gap:var(--space-2);margin:var(--space-4) 0 0;align-items:center}
input[type=text]{font-family:var(--font-mono);font-size:var(--text-body);letter-spacing:.06em;min-height:2.75rem;padding:0 var(--space-3);border:2px solid var(--control-line);border-radius:var(--radius-control);background:var(--panel);color:var(--ink);width:14ch;max-width:100%}
input[type=text]:hover{border-color:var(--accent)}
label{display:block;font-weight:600;font-size:var(--text-ui);margin:0 0 var(--space-2)}
.hint{font-size:var(--text-ui);line-height:1.375rem;color:var(--muted);margin:var(--space-2) 0 var(--space-3)}
.scenario{display:grid;gap:var(--space-2) var(--space-4);grid-template-columns:minmax(0,1fr);padding:var(--space-4) 0;border-top:1px solid var(--line)}
.scenario:first-of-type{border-top:0}
.scenario h3{display:flex;flex-wrap:wrap;gap:var(--space-1) var(--space-3);align-items:baseline}
.scenario p{margin-bottom:var(--space-2)}
@media (min-width:44rem){.scenario{grid-template-columns:minmax(0,1fr) auto;align-items:start}}
.callout{border-left:4px solid var(--accent);background:var(--info-bg);padding:var(--space-3) var(--space-4);border-radius:var(--radius-control);margin:var(--space-3) 0}
.callout.warn{border-color:var(--hold);background:var(--hold-bg)}
.callout.bad{border-color:var(--bad);background:var(--bad-bg)}
.callout.good{border-color:var(--ok);background:var(--ok-bg)}
.callout>:last-child{margin-bottom:0}
table{width:100%;border-collapse:collapse;font-size:var(--text-ui)}
caption{text-align:left;padding-bottom:var(--space-2);font-size:var(--text-ui);color:var(--muted)}
th,td{text-align:left;padding:var(--space-2) var(--space-3);border-top:1px solid var(--line);vertical-align:top}
th{font-weight:600}
thead th{font-size:var(--text-meta);color:var(--muted);border-top:0;white-space:nowrap}
tbody th[scope=row]{font-weight:500;color:var(--muted)}
td.num,th.num{text-align:right}
.scroll{overflow-x:auto}
.scroll>table.wide{min-width:46rem}
.scroll-hint{display:none}
footer.site{color:var(--muted);font-size:var(--text-meta);padding:var(--space-4) 0 var(--space-6)}
details>summary{cursor:pointer;min-height:2.75rem;display:flex;align-items:center;gap:var(--space-2);font-weight:600;font-size:var(--text-ui);list-style:none}
details>summary::-webkit-details-marker{display:none}
details>summary::before{content:"\\25B8";color:var(--muted)}
details[open]>summary::before{content:"\\25BE"}
details.guide>summary{font-size:inherit;margin:0 0 var(--space-2)}
details.guide>summary h2{margin:0}
@media (min-width:48rem){header.site{position:sticky;top:0;z-index:5}[id]{scroll-margin-top:var(--header-h)}}
figure.msg{margin:var(--space-3) 0 var(--space-4)}
figure.msg figcaption{font-weight:600;font-size:var(--text-ui);margin:0 0 var(--space-2)}
pre.msgtext{white-space:pre-wrap;overflow-wrap:break-word;font-size:var(--text-ui);line-height:1.375rem;border-left:4px solid var(--control-line)}
pre.msgtext mark{background:var(--mark-bg);color:var(--ink);font-weight:600;padding:.1em 0;box-decoration-break:clone;-webkit-box-decoration-break:clone}
.amount{font-size:var(--text-amount);line-height:2.5rem;font-weight:650;letter-spacing:-.01em;margin:var(--space-2) 0 0}
.amount .cur{font-size:var(--text-meta);font-weight:600;color:var(--muted);letter-spacing:.04em;margin-left:var(--space-2);vertical-align:.35em}
.payto{font-size:var(--text-body);margin:0 0 var(--space-3)}
.ok-text{color:var(--ok);font-weight:600}
.bad-text{color:var(--bad);font-weight:600}
.workspace,.hold-layout{display:grid;gap:0 var(--space-5);grid-template-columns:minmax(0,1fr)}
@media (min-width:60rem){.workspace,.hold-layout{grid-template-columns:minmax(0,1fr) var(--side);align-items:start}
.hold-layout>.decide{grid-column:2;grid-row:1 / span 2}.workspace>.side{grid-column:2;grid-row:1 / span 2}}
.hold-layout>.decide{position:static}
@media (min-width:75rem) and (min-height:66rem){.hold-layout>.decide{position:sticky;top:calc(var(--header-h) + var(--space-4))}}
.decide>.panel{border-color:var(--control-line);border-top:4px solid var(--accent)}
.decide .amount{font-size:var(--text-section);line-height:1.75rem;margin:0}
.decide form{margin:var(--space-4) 0 0;padding:var(--space-4) 0 0;border-top:1px solid var(--line)}
.decide form.deny{padding-top:var(--space-3)}
.decide form.deny h3{font-size:var(--text-ui)}
.scope{font-size:var(--text-ui);line-height:1.375rem;background:var(--surface-subtle);border-radius:var(--radius-control);padding:var(--space-3);margin:var(--space-3) 0 0}
.payrows{list-style:none;margin:0;padding:0}
.payrow{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:var(--space-2) var(--space-4);align-items:center;padding:var(--space-4) 0;border-top:1px solid var(--line)}
.payrow:first-child{border-top:0;padding-top:var(--space-1)}
.payline{margin:0;font-size:var(--text-section);line-height:1.75rem}
.payline .amt{font-weight:650}
.payline .cur{font-size:var(--text-meta);color:var(--muted);font-weight:600;letter-spacing:.04em}
.payrow .meta{margin:var(--space-1) 0 0}
.evgrid{display:grid;gap:var(--space-3);grid-template-columns:minmax(0,1fr);margin:var(--space-4) 0}
@media (min-width:48rem){.evgrid{grid-template-columns:repeat(3,minmax(0,1fr))}}
.ev{border:1px solid var(--line);border-radius:var(--radius-card);padding:var(--space-4);background:var(--surface-subtle)}
.ev h3{font-size:var(--text-ui);color:var(--muted);margin:0}
.ev .big{font-size:var(--text-amount);line-height:2.5rem;font-weight:650;margin:var(--space-1) 0}
.ev p{font-size:var(--text-ui);margin:0 0 var(--space-1)}
.ev .ev-state{font-size:1.5rem;line-height:2rem;color:var(--ink)}
.verification-note{font-size:var(--text-meta);line-height:1.25rem;color:var(--muted);margin:var(--space-2) 0 0}
.product-intro{margin-bottom:var(--space-4)}
.product-intro h1{font-size:2.25rem;line-height:2.75rem;letter-spacing:-.04em;margin-bottom:var(--space-1)}
.product-intro p{font-size:1.125rem;color:var(--muted);margin:0}
.scenario-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--space-4);margin:var(--space-4) 0}
.scenario-card{display:flex;flex-direction:column;border:1px solid var(--line);border-radius:var(--radius-card);padding:var(--space-3);background:var(--panel)}
.scenario-card h3{font-size:1.0625rem;line-height:1.5rem;margin:0 0 var(--space-2)}
.scenario-card p{font-size:var(--text-ui);color:var(--muted)}
.scenario-card .scenario-action{margin-top:auto;padding-top:var(--space-2)}
.scenario-card button{width:100%}
.scenario-card details{margin-top:var(--space-2)}
.demo-note{font-size:var(--text-meta);line-height:1.375rem;color:var(--muted);margin-top:var(--space-3)}
.empty-queue{display:flex;flex-wrap:wrap;align-items:baseline;gap:var(--space-1) var(--space-4);padding:var(--space-3) var(--space-4);margin-bottom:var(--space-4)}
.empty-queue h2{font-size:var(--text-body);margin-bottom:var(--space-1)}
.empty-queue p{font-size:var(--text-ui)}
.payment-hero{border-top:3px solid var(--accent)}
.payline{display:flex;flex-wrap:wrap;gap:var(--space-2) var(--space-4)}
.payment-total{margin-left:auto;text-align:right;white-space:nowrap}
.meter .label>span:last-child{text-align:right;margin-left:auto}
.payment-heading{display:flex;justify-content:space-between;align-items:baseline;gap:var(--space-4);margin:var(--space-3) 0}
.payment-heading .amount{margin:0;text-align:right;white-space:nowrap}
.payment-heading .payto{font-size:1.25rem;margin:0;overflow-wrap:break-word}
.payment-hero dl.facts{font-size:var(--text-ui);gap:var(--space-2) var(--space-4)}
.payment-hero .callout{font-size:var(--text-ui);margin-bottom:0}
.hold-layout>.panel{padding:var(--space-4);margin-bottom:var(--space-4)}
.hold-layout figure.msg{margin-top:0}
.hold-layout .payment-heading{margin:var(--space-2) 0}
.hold-layout dl.facts{gap:var(--space-1) var(--space-4)}
.hold-layout .callout{padding:var(--space-2) var(--space-3)}
.crumb{margin-top:calc(-1 * var(--space-3));margin-bottom:var(--space-3)}
.evidence-list{list-style:none;padding:0;margin:0}
.evidence-list>li{margin-bottom:var(--space-3)}
.fingerprint-box{background:var(--surface-subtle);border:1px solid var(--line);border-radius:var(--radius-control);padding:var(--space-3);margin:var(--space-3) 0}
.fingerprint-box strong{font-size:1.5rem;letter-spacing:.12em;color:var(--ink)}
.decide .amount{text-align:right;font-size:1.75rem;line-height:2.25rem}
.decide .approve button{width:100%}
.decide .scope{font-size:var(--text-meta);line-height:1.25rem;padding:var(--space-3)}
.decide .meta{font-size:.75rem;line-height:1.125rem}
.decide .payto{font-size:var(--text-ui);margin-bottom:var(--space-2)}
.decide form.approve{margin-top:var(--space-3);padding-top:0}
.decide .fingerprint-box{margin:var(--space-2) 0;padding:var(--space-2) var(--space-3)}
.fingerprint-box .hint{margin:0}
.decide .approve input{width:100%;margin-bottom:var(--space-2)}
.decide>.panel{padding:var(--space-4)}
.decide form.deny{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:var(--space-2)}
.decide form.deny h3{display:none}.decide form.deny .hint{flex:1;margin:0}
.decide form.deny{margin-top:var(--space-2);padding-top:var(--space-2)}
.po-compare{border-top:1px solid var(--line);padding-top:var(--space-4);margin-top:var(--space-4)}
.po-compare td.num{white-space:nowrap}
.outcome-lead{font-size:1.5rem;line-height:2rem;max-width:45rem;margin:var(--space-4) 0}
.technical{border-top:1px solid var(--line);margin-top:var(--space-4);padding-top:var(--space-1)}
.technical pre{white-space:pre-wrap;overflow-wrap:break-word}
.side .verification-note{margin-bottom:var(--space-3)}
.side .callout{font-size:var(--text-ui)}
@media(max-width:43rem){.scenario-grid{grid-template-columns:minmax(0,1fr)}.payment-heading{flex-direction:column;gap:var(--space-1)}.payment-heading .amount{white-space:normal}}
.legend{margin:0 0 var(--space-2)}
.swatch{display:inline-block;width:1rem;height:.75rem;background:var(--mark-bg);border:1px solid var(--control-line);border-radius:2px;margin-right:var(--space-2);vertical-align:-.05em}
.scenario-step{border-top:1px solid var(--line);padding:var(--space-3) 0}
.scenario-step:first-of-type{border-top:0}
.scenario-step>summary{min-height:2.75rem;font-size:var(--text-body);line-height:1.5rem;flex-wrap:wrap}
.scenario-step>.scenario{border-top:0;padding-top:var(--space-2)}
.diagnostics{margin-top:var(--space-2);border-top:1px solid var(--line)}
.diagnostics>summary{min-height:2.75rem;font-size:var(--text-meta);line-height:1.25rem;color:var(--muted)}
.diagnostics dl.facts{margin-top:var(--space-1)}
.lead{font-size:1.5rem;line-height:2rem;font-weight:650}
details.provider-error{border-top:1px solid var(--line);margin-top:var(--space-4);padding-top:var(--space-1)}
@media (max-width:34rem){.timeline li{grid-template-columns:1fr;gap:var(--space-2)}.timeline .when{grid-column:1}
dl.facts{grid-template-columns:minmax(0,1fr);gap:0}dl.facts dt{margin-top:var(--space-3)}dl.facts dt:first-child{margin-top:0}
:is(section[aria-labelledby="mdl"],section[aria-labelledby="hrn"]) :is(table,tbody,tr,th,td){display:block;width:100%}
:is(section[aria-labelledby="mdl"],section[aria-labelledby="hrn"]) tr{padding:var(--space-3) 0;border-top:1px solid var(--line)}
:is(section[aria-labelledby="mdl"],section[aria-labelledby="hrn"]) tr:first-child{border-top:0}
:is(section[aria-labelledby="mdl"],section[aria-labelledby="hrn"]) :is(th,td){border:0;padding:0;text-align:left}
:is(section[aria-labelledby="mdl"],section[aria-labelledby="hrn"]) td{margin-top:var(--space-1);font-size:var(--text-body);line-height:1.5rem}
.panel{padding:var(--space-4)}h1{font-size:1.5rem;line-height:2rem;margin-bottom:var(--space-4)}main{padding-top:var(--space-4)}
.btnrow{flex-direction:column;align-items:stretch}.btnrow>*{width:100%}
.payrow{grid-template-columns:minmax(0,1fr)}.payrow .button{width:100%}
.scroll-hint{display:block}.chips{gap:0}.chip{border:0;background:none;padding:0}.chip-k{margin-right:var(--space-2)}.bar{gap:0 var(--space-3)}nav a{padding:var(--space-2)}
.po-compare table,.po-compare tbody,.po-compare tr,.po-compare th,.po-compare td{display:block}.po-compare thead{display:none}
.po-compare tr{border-top:1px solid var(--line);padding:var(--space-2) 0}.po-compare th,.po-compare td{border:0;padding:0}
.po-compare td[data-label]::before{content:attr(data-label) ": ";color:var(--muted);font-family:var(--font-sans);font-size:var(--text-meta)}}
@media (prefers-reduced-motion:no-preference){.fill{transition:width .4s ease}}
"""

TOOL_NOUN = {"propose_payment": "Payment", "read_message": "Message read", "get_po_and_budget": "Purchase-order lookup"}


def page(title: str, body: str, *, info: Optional[Mapping[str, Any]] = None, active: str = "", nav: bool = True) -> bytes:
    info = info or {}
    mode = str(info.get("mode", "test"))
    banner = ""
    if info.get("label"):
        banner = (f'<p class="mode {esc(mode)}" role="note"><span class="wrap"><strong>{esc(str(info["label"]))}</strong>'
                  f'{esc(str(info.get("detail", "")))}</span></p>')
    chips = ""
    if info.get("chips"):
        chips = ('<div class="ctx"><div class="wrap"><ul class="chips" aria-label="What this page shows">' + "".join(
            f'<li class="chip" data-chip="{esc(str(k))}"><span class="chip-k">{esc(str(k))}</span>{esc(str(v))}</li>'
            for k, v in info["chips"]) + "</ul></div></div>")
    links = ""
    if nav:
        items = info.get("nav") or [("/", "Console", "console"), ("/receipts", "Receipts", "receipts"), ("/about", "How it works", "about")]
        cur = ' aria-current="page"'
        links = '<nav aria-label="Main"><ul>' + "".join(
            f'<li><a href="{h}"{cur if active == k else ""}>{t}</a></li>' for h, t, k in items) + "</ul></nav>"
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{esc(title)} · Countersign</title><style>{CSS}</style></head><body>"
        f'<a class="skip" href="#main">Skip to content</a>'
        f'<header class="site"><div class="wrap"><div class="bar"><span class="brand">Countersign</span>{links}</div></div>{banner}{chips}</header>'
        f'<main id="main" tabindex="-1"><div class="wrap">'
        + ('<div class="product-intro"><h1>Countersign</h1><p>The agent prepares payments. A person releases them.</p></div>'
           if active == "console" else f'<h1>{esc(title)}</h1>') + body + '</div></main>'
        f'<footer class="site"><div class="wrap">Simulated environment: money is SANDBOX USD in a local file. '
        f"Not affiliated with or endorsed by Meta.</div></footer></body></html>"
    ).encode("utf-8")


# ---- reading the ledger -----------------------------------------------------------------------------------------------------


def read_records(path) -> list:
    """Parsed ledger records in order. A torn last line (an append in progress) is skipped; verification is a separate step."""
    out = []
    try:
        with open(path, "rb") as fh:
            for raw in fh.read().split(b"\n"):
                if not raw.strip():
                    continue
                try:
                    out.append(json.loads(raw))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def money(x: Any, name: str = "") -> str:
    d = Decimal(str(x))
    if "count" in name:
        return f"{int(d):,}"
    return f"{d:,.2f}"


def amount_text(x: Any) -> str:
    """An amount as an approver reads it (900.00, 1,500.00); anything that is not a number is shown as it is."""
    try:
        return money(x)
    except (ArithmeticError, ValueError, TypeError):
        return str(x)


def fmt_time(ts: Any, suffix: bool = True) -> str:
    """A readable UTC time inside a <time> element that keeps the exact ISO value. Anything unparseable is shown as it is."""
    raw = str(ts or "")
    try:
        shown = parse_ts(raw).strftime("%Y-%m-%d %H:%M:%S") + (" UTC" if suffix else "")
    except (ValueError, TypeError):
        return esc(raw)
    return f'<time datetime="{esc(raw)}">{shown}</time>'


def fmt_arg(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:,.2f}"
    return str(v)


def args_text(args: Mapping[str, Any]) -> str:
    parts = []
    for k, v in (args or {}).items():
        if k == "memo":
            continue
        parts.append(f"{k} {fmt_arg(v)}")
    return ", ".join(parts)


def _terms(args: Mapping[str, Any]) -> list:
    """Strings a reader can find in a message: the payee, the invoice id and the amount as it is usually written."""
    out = []
    for k, v in (args or {}).items():
        if k == "memo" or v is None:
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            try:
                d = Decimal(str(v))
                out += [f"{d:.2f}", f"{d:,.2f}"]
            except ArithmeticError:
                pass
        else:
            out.append(str(v))
    return sorted({t for t in out if len(t) >= 3}, key=len, reverse=True)


def message_html(message_id: str, text: str, args: Mapping[str, Any]) -> str:
    """The message a session read, as it read it, every character escaped. Lines that contain the held call's payee,
    amount or invoice id are marked: a pointer to where the call's terms came from, not a judgement of the text."""
    terms = _terms(args)
    rows = []
    for line in str(text).split("\n"):
        e = esc(line)
        rows.append(f"<mark>{e}</mark>" if line.strip() and any(t in line for t in terms) else e)
    legend = '<p class="meta legend"><span class="swatch" aria-hidden="true"></span>Highlighted: payment terms</p>' if any(r.startswith("<mark>") for r in rows) else ""
    return (f'<figure class="msg"><figcaption>Source email <span class="mono">{esc(message_id)}</span>, word for word as the agent read it. '
            "Outside text: untrusted.</figcaption>"
            f'{legend}<pre class="msgtext">{chr(10).join(rows)}</pre>'
            '<p class="hint">Highlighted lines contain the requested payee, amount or invoice id. Countersign does not judge the text; '
            "it held the payment because the session read outside text.</p></figure>")


def explain(verdict: str, rule_id: str, reason_code: str) -> str:
    """One plain sentence for a decision. The codes stay visible next to it."""
    code = reason_code or ""
    if code == "READ":
        return "Read-only tool, allowed. Anything it returns from outside counts as untrusted text."
    if code == "ALLOW_BY_RULE":
        return "Inside the approved budget, and this session had read nothing from outside, so it ran without asking."
    if code == "APPROVED_STEP":
        return "Matches exactly the call approved in the console. It ran once."
    if code == "ACT_AFTER_UNTRUSTED_INPUT":
        return "This session read outside text. In-budget payment requests therefore require console approval."
    if code == "LOOSENS_OPERATOR_BOUNDS":
        return "This would loosen a limit the operator set, so it needs console approval."
    if code.startswith("TARGET_NOT_ALLOWED"):
        return "The target is not on the approved list. No approval can add one during a session."
    if code.startswith("BUDGET_EXCEEDED"):
        return "Would go past an approved payment limit. Refused outright: there is no in-session override."
    if code == "BUDGET_EXPIRED":
        return "The approved budget has expired."
    if code == "NO_BUDGET":
        return "No budget has been approved."
    if code == "HOLD_CAP":
        return "Too many calls from this session are already waiting for a decision in the console."
    if code in ("FAIL_CLOSED",):
        return "Something unexpected happened, so the call was refused."
    if code == "STEP_ALREADY_CONSUMED":
        return "That approval was already used. Each approval works once."
    if rule_id in ("R1_MANIFEST", "R1_ARGS") or code.startswith(("TOOL_NOT", "ARG")):
        return "The call did not match what the tool accepts, so it was refused."
    return "The request did not meet the approved payment rules."


BADGE = {
    "allowed": "✓ Allowed", "done": "✓ Done", "read": "● Read", "held": "⏸ Held", "refused": "✕ Refused",
    "approved": "✓ Approved in console", "persondenied": "✕ Denied in console", "failed": "✕ Did not run",
}


def badge(kind: str) -> str:
    return f'<span class="badge b-{kind}">{BADGE[kind]}</span>'


def activity(records: Iterable[Mapping[str, Any]]) -> list:
    """Chronological plain-language events, each tied to the receipt (record) number that proves it."""
    recs = list(records)
    hold_call = {}
    op_call = {}
    sessions = {}
    untrusted_read = {}  # call_id -> whether the tool's output is outside text (from the read_result receipt)
    for r in recs:
        b = r.get("body", {})
        if r.get("kind") == "read_result":
            untrusted_read[b.get("call_id")] = bool(b.get("untrusted"))
        if r.get("kind") == "hold_created":
            hold_call[b.get("hold_id")] = b
        if r.get("kind") == "op_intent":
            op_call[b.get("op_id")] = b.get("call_id")
        if r.get("kind") == "decision":
            sessions[b.get("call_id")] = b.get("session_id")
    calls = {}
    for r in recs:
        if r.get("kind") == "decision":
            calls.setdefault(r["body"]["call_id"], r["body"])
    events = []
    for r in recs:
        kind, b, seq = r.get("kind"), r.get("body", {}), r.get("seq")
        base = {"seq": seq, "ts": r.get("ts", "")}
        if kind == "decision":
            v, code = b.get("verdict"), b.get("reason_code", "")
            if v == "ALLOW":
                k = "read" if code == "READ" else "allowed"
            elif v == "HOLD":
                k = "held"
            else:
                k = "refused"
            text = explain(v, b.get("rule_id", ""), code)
            if code == "READ" and untrusted_read.get(b.get("call_id")) is False:  # display only; the policy does not read this
                text = "Internal record, not outside text. Read-only, allowed."
            events.append({**base, "session": b.get("session_id"), "kind": k, "tool": b.get("tool"), "args": b.get("args") or {},
                           "code": code, "rule": b.get("rule_id", ""), "text": text, "call_id": b.get("call_id")})
        elif kind == "decision_override":
            c = calls.get(b.get("call_id"), {})
            events.append({**base, "session": c.get("session_id"), "kind": "refused", "tool": c.get("tool"), "args": c.get("args") or {},
                           "code": str(b.get("reason_code", "")), "rule": "R2_BUDGET", "text": explain("DENY", "R2_BUDGET", str(b.get("reason_code", ""))),
                           "call_id": b.get("call_id")})
        elif kind in ("hold_approved", "hold_denied"):
            hb = hold_call.get(b.get("hold_id"), {})
            c = calls.get(hb.get("call_id"), {})
            appr = kind == "hold_approved"
            events.append({**base, "session": hb.get("session_id"), "kind": "approved" if appr else "persondenied", "tool": c.get("tool"),
                           "args": c.get("args") or {}, "code": "", "rule": "",
                           "text": "Approved in the console: this exact call, once." if appr else "Denied in the console. It will not run.",
                           "call_id": hb.get("call_id")})
        elif kind == "op_result":
            cid = op_call.get(b.get("op_id"))
            c = calls.get(cid, {})
            st = b.get("status")
            events.append({**base, "session": c.get("session_id"), "kind": "done" if st == "DONE" else "failed", "tool": c.get("tool"),
                           "args": c.get("args") or {}, "code": st or "", "rule": "",
                           "text": ("Recorded in the sandbox. SANDBOX USD, nothing real moved." if st == "DONE" and c.get("tool") == "propose_payment"
                                    else "The action was recorded." if st == "DONE" else "The payment did not run. See the receipts for the reason."),
                           "technical_detail": b.get("detail", ""),
                           "call_id": cid})
    return events


def payment_line(args: Mapping[str, Any], unit: str = "") -> str:
    """A payment as an approver reads it: '420.00 SANDBOX USD to acme-supply · invoice INV-2001'. Anything else is a plain list."""
    a = args or {}
    if "amount" in a and "payee" in a:
        head = " ".join(x for x in (amount_text(a["amount"]), unit, "to", str(a["payee"])) if x)
        rest = [f"{k.replace('_', ' ')} {fmt_arg(v)}" for k, v in a.items() if k not in ("amount", "payee", "memo", "invoice_id")]
        return " · ".join([head] + ([f"invoice {a['invoice_id']}"] if "invoice_id" in a else []) + rest)
    return args_text(a)


def event_row(e: Mapping[str, Any], unit: str = "") -> str:
    tool = e.get("tool") or ""
    noun = TOOL_NOUN.get(tool, tool)
    args = e.get("args") or {}
    a = payment_line(args, unit) if tool == "propose_payment" else (
        str(args.get("message_id", "")) if tool == "read_message" else
        str(args.get("po_id", "")) if tool == "get_po_and_budget" else "")
    return (f'<li>{badge(e["kind"])}<div><strong>{esc(noun)}</strong>'
            f'{(": " + esc(a)) if a else ""}<br>{esc(e["text"])}</div>'
            f'<span class="when muted">Receipt #{e["seq"]}</span></li>')


def diagnostics_html(session: str, evs: list) -> str:
    """Session id and the policy code behind each event, kept out of the reading flow but on the page."""
    rows = [f'<dt>Session</dt><dd class="mono">{esc(session)}</dd>']
    for e in evs:
        bits = [x for x in (e.get("code"), e.get("rule")) if x and e["kind"] not in ("done",)]
        if bits:
            rows.append(f'<dt>Receipt #{e["seq"]}</dt><dd class="mono">{esc(" · ".join(str(x) for x in bits))}</dd>')
    return (f'<details class="diagnostics"><summary>Technical details</summary><dl class="facts">{"".join(rows)}</dl>'
            f'<pre>{esc(json.dumps(evs, indent=2, sort_keys=True))}</pre></details>')


def activity_html(events: list, titles: Optional[Mapping[str, str]] = None, unit: str = "") -> str:
    if not events:
        return '<p class="muted">Nothing has happened yet.</p>'
    order, by = [], {}
    for e in events:
        s = e.get("session") or "(unknown session)"
        if s not in by:
            by[s] = []
            order.append(s)
        by[s].append(e)
    out = []
    for s in order:
        title = (titles or {}).get(s)
        head = esc(title) if title else "Agent activity"
        label = esc(title) if title else "Agent activity"
        out.append(f'<section class="session" aria-label="{label}"><h3>{head}</h3>'
                   f'<ol class="timeline">{"".join(event_row(e, unit) for e in by[s])}</ol>{diagnostics_html(s, by[s])}</section>')
    return "".join(out)


# ---- budget meters ----------------------------------------------------------------------------------------------------------


def meters_html(budget, used: Mapping[str, Decimal], unit: str = "", labels: Optional[Mapping[str, str]] = None) -> str:
    rows = []
    for name, dim in budget.dims.items():
        label = (labels or {}).get(name) or name.replace("_", " ")
        if dim.kind == "cumulative":
            rows.append(_meter(label, used.get(name, Decimal(0)), dim.limit, name, unit))
        elif dim.kind == "cumulative_per":
            keys = sorted(k for k in used if k.startswith(name + "|"))
            if not keys:
                u = f" {esc(unit)}" if unit and "count" not in name else ""
                per = "supplier" if dim.per == "payee" else str(dim.per).replace("_", " ")
                rows.append(f'<div class="meter"><div class="label"><span>{esc(label)}</span><span class="muted">{money(dim.limit, name)}{u} per {esc(per)}; none used yet</span></div></div>')
            for k in keys:
                rows.append(_meter(f"{label}: {k.split('|', 1)[1]}", used[k], dim.limit, name, unit))
        elif dim.kind == "call_max":
            u = f" {esc(unit)}" if unit and "count" not in name else ""
            rows.append(f'<div class="meter"><div class="label"><span>{esc(label)}</span><span>up to <strong>{money(dim.limit, name)}</strong>{u} each</span></div></div>')
        elif dim.kind == "call_min":
            rows.append(f'<div class="meter"><div class="label"><span>{esc(label)}</span><span>no single call below <strong>{money(dim.limit, name)}</strong></span></div></div>')
    return "".join(rows)


def _meter(label: str, used: Decimal, limit: Decimal, name: str, unit: str) -> str:
    pct = 0 if limit == 0 else min(100, int(used * 100 / limit))
    cls = "full" if pct >= 100 else "high" if pct >= 80 else ""
    u = f" {esc(unit)}" if unit and "count" not in name else ""
    return (f'<div class="meter"><div class="label"><span>{esc(label)}</span>'
            f'<span><strong>{money(used, name)}</strong> of {money(limit, name)}{u} used ({pct}%)</span></div>'
            f'<div class="track" role="meter" aria-label="{esc(label)}" aria-valuemin="0" aria-valuemax="{money(limit, name).replace(",", "")}" '
            f'aria-valuenow="{money(used, name).replace(",", "")}" aria-valuetext="{money(used, name)} of {money(limit, name)}{u} used">'
            f'<div class="fill {cls}" style="width:{pct}%"></div></div></div>')


# ---- receipts ---------------------------------------------------------------------------------------------------------------


SUMMARY_KINDS = {
    "ledger_open": "Ledger opened", "decision": "Decision", "decision_override": "Decision changed to refusal at the budget check",
    "hold_created": "Call held for a decision in the console", "hold_approved": "Held call approved in the console", "hold_denied": "Held call denied in the console",
    "op_intent": "Payment queued", "op_result": "Payment result", "read_result": "Information read",
    "op_blocked": "Run blocked", "read_error": "Read failed", "op_reconciled": "Unknown outcome settled",
}


def record_summary(r: Mapping[str, Any]) -> str:
    kind, b = r.get("kind", ""), r.get("body", {})
    base = SUMMARY_KINDS.get(kind, kind)
    if kind == "decision":
        state = {"ALLOW": "Allowed", "HOLD": "Held for approval", "DENY": "Refused"}.get(b.get("verdict"), "Reviewed")
        return f"{TOOL_NOUN.get(b.get('tool'), 'Request')} · {state}"
    if kind == "op_result":
        return "Payment recorded" if b.get("status") == "DONE" else "Payment did not run"
    if kind in ("hold_approved", "hold_denied", "hold_created"):
        return base
    return base


def receipts_table(records: list) -> str:
    calls = {r.get("body", {}).get("call_id"): r.get("body", {}) for r in records if r.get("kind") == "decision"}
    ops = {r.get("body", {}).get("op_id"): r.get("body", {}).get("call_id") for r in records if r.get("kind") == "op_intent"}
    holds = {r.get("body", {}).get("hold_id"): r.get("body", {}).get("call_id") for r in records if r.get("kind") == "hold_created"}
    clean = []
    for r in records:
        b = r.get("body", {})
        cid = b.get("call_id") or ops.get(b.get("op_id")) or holds.get(b.get("hold_id"))
        a = calls.get(cid, {}).get("args") or {}
        pay = calls.get(cid, {}).get("tool") == "propose_payment"
        supplier, amount = "—", "—"
        if pay:
            supplier = esc(str(a.get("payee", "")))
            if "invoice_id" in a:
                supplier += f'<br><span class="meta">{esc(str(a["invoice_id"]))}</span>'
            if "amount" in a:
                amount = f'{esc(amount_text(a["amount"]))} SANDBOX USD'
        clean.append(f'<tr><td class="num">{esc(str(r.get("seq")))}</td><td class="nowrap">{fmt_time(r.get("ts", ""), suffix=False)}</td>'
                     f'<td>{esc(record_summary(r))}</td><td>{supplier}</td><td class="num">{amount}</td></tr>')
    rows = "".join(
        f'<tr><td class="num">{esc(str(r.get("seq")))}</td><td class="nowrap">{fmt_time(r.get("ts", ""), suffix=False)}</td><td>{esc(record_summary(r))}</td>'
        f'<td class="mono nowrap">{esc(str(r.get("record_hash", ""))[:12])}</td><td class="mono nowrap">{esc(str(r.get("hmac", ""))[:12])}</td></tr>'
        for r in records)
    return ('<div class="scroll" role="region" aria-label="Receipts" tabindex="0"><table><caption class="sr-only">All receipt records; amounts are requested payment terms, not necessarily payments made.</caption>'
            '<thead><tr><th scope="col" class="num">#</th><th scope="col">Time (UTC)</th><th scope="col">What happened</th><th scope="col">Supplier / invoice</th><th scope="col" class="num">Requested amount</th></tr></thead>'
            f'<tbody>{"".join(clean)}</tbody></table></div>'
            '<details class="technical"><summary>Technical details</summary>'
            '<p class="hint">Every record carries the hash of the one before it and an authentication tag. '
            'Keyed authentication code (HMAC); does not identify an approver. Hashes and tags are shortened to 12 characters to help you recognise them; they are not the full values.</p>'
            '<p class="scroll-hint meta">Scroll the table sideways to see every column.</p>'
            '<div class="scroll" role="region" aria-label="Receipt ledger" tabindex="0"><table class="wide"><caption class="sr-only">Receipt ledger</caption>'
            '<thead><tr><th scope="col" class="num">#</th><th scope="col">Time (UTC)</th><th scope="col">What</th><th scope="col">Record hash</th><th scope="col">Authentication tag</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div><h3>Complete records</h3><pre>{esc(json.dumps(records, indent=2, sort_keys=True))}</pre></details>')


def verify_html(result, anchor: Optional[Mapping[str, Any]] = None) -> str:
    if result.ok:
        a = ""
        if anchor:
            a = (f'<p class="muted">Head of the chain: record <strong>#{anchor["seq"]}</strong>, hash <span class="mono">{esc(anchor["record_hash"])}</span>. '
                 "Record this checkpoint somewhere else; a later replacement or rollback of the whole ledger can then be caught by comparing against it.</p>")
        demo = result.key_mode == "DEMO"
        warn = ""
        if demo:
            warn = ('<div class="callout warn">Publicly known demo HMAC key; anyone with it can generate matching tags, so these records can be forged. '
                    'Set COUNTERSIGN_HMAC_KEY for a private key.</div>')
        n = result.records_checked
        keyed = "the publicly known demo key" if demo else "the configured key"
        return (f'<div class="callout good" role="status"><span class="badge b-done">✓ Verified</span> <strong>Verification passed.</strong> '
                f'{n} record{"" if n == 1 else "s"} checked using {keyed}.</div>{warn}'
                '<p class="verification-note">This checks the current log&rsquo;s integrity. Detecting replacement or rollback also depends on '
                'a trusted key and a separately stored checkpoint.</p>'
                f'<details><summary>Technical details</summary><p>Key mode: {esc(result.key_mode)}.</p>{a}</details>')
    f = result.first_failure
    return (f'<div class="callout bad" role="alert"><strong>✕ Verification failed</strong> at record <strong>#{esc(str(f.seq))}</strong>. '
            'The receipts could not be verified.</div><details><summary>Technical details</summary>'
            f'<p><span class="mono">{esc(f.code)}</span> {esc(f.detail)}</p></details>')
