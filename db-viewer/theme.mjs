// The app's look (web/src/app/globals.css), copied: this viewer shares no code with the web app. Light only.
export const STYLE = `
:root{color-scheme:light;--ink:#131313;--text:#292929;--sub:#505050;--muted:#666666;--line:#e1e1e1;--strong:#dadada;
  --fill:#f3f3f3;--page:#f8f8f8;--hover:#e9e9e9;--card:#fff;--accent:#3b63fb;--link:#2b52d9;--brand:#eb1000;--teal:#3fa89b;
  --good:#1f6b61;--good-soft:#e3f3f0;--warn:#7a430d;--warn-soft:#fef0dc;--bad:#a8120e;--bad-soft:#fdecec;--tint:#eef2ff}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 "Source Sans 3","Source Sans Pro",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:#fff;color:var(--text);display:flex;flex-direction:column;height:100vh}
a{color:var(--link)}:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.top{display:flex;align-items:center;gap:12px;height:60px;padding:0 20px;flex:none}
.mark{width:30px;height:30px}
.top b{font-size:20px;color:var(--ink)}.pill{padding:2px 10px;border-radius:99px;background:var(--hover);font-size:12px;font-weight:700}
.top .right{margin-left:auto;display:flex;gap:8px}.chip{padding:3px 12px;border:1px solid var(--strong);border-radius:99px;font-size:13px;color:var(--sub)}
.shell{display:flex;flex:1;min-height:0}
.side{display:flex;flex-direction:column;gap:4px;width:200px;flex:none;padding:4px 12px 16px;overflow:auto}
.side a{display:flex;align-items:center;min-height:42px;padding:0 14px;border-radius:10px;color:var(--text);text-decoration:none}
.side a:hover{background:var(--fill)}.side a[aria-current]{background:var(--hover);color:var(--ink);font-weight:700}
.side a.sub-place{min-height:30px;padding:0 14px 0 28px;font-size:13px;color:var(--sub)}
.side .last{margin-top:auto;color:var(--bad)}
main{flex:1;min-width:0;overflow:auto;margin:0 14px 14px 0;padding:24px 28px 40px;border:1px solid var(--line);border-radius:16px;background:var(--page)}
.page{max-width:1200px}.page:has(.map){max-width:none}
h2{margin:0 0 4px;font-size:30px;line-height:1.2;color:var(--ink);text-wrap:balance}h3{margin:28px 0 10px;font-size:18px;color:var(--ink)}h4{margin:16px 0 8px;font-size:15px;color:var(--ink)}
p{max-width:75ch}.sub{color:var(--muted);margin:0 0 14px}.crumb{margin:0 0 4px;font-size:13px}.crumb a{text-decoration:none}
.head{display:flex;flex-wrap:wrap;align-items:flex-end;gap:12px}.head>div:first-child{margin-right:auto}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px 18px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:14px 0}
.stat{display:flex;flex-direction:column;gap:4px;align-items:flex-start}.stat span{color:var(--muted);font-size:13px}.stat b{font-size:22px;line-height:1.25;color:var(--ink);overflow-wrap:anywhere}.stat .btn{margin-top:auto}
.btn,button{display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:42px;padding:0 20px;border-radius:99px;border:2px solid var(--strong);background:var(--card);color:var(--text);font:inherit;font-weight:700;text-decoration:none;cursor:pointer;white-space:nowrap}
.btn:hover,button:hover{background:var(--fill)}.btn.small{min-height:32px;padding:0 14px;font-size:13px}
.btn.primary,button.primary{background:var(--accent);border-color:var(--accent);color:#fff}.btn.dark,button.dark{background:var(--ink);border-color:var(--ink);color:#fff}
button.danger{background:var(--bad);border-color:var(--bad);color:#fff}.btn.primary:hover,button.primary:hover,button.dark:hover,button.danger:hover{filter:brightness(1.12)}
.pills{display:inline-flex;flex-wrap:wrap;gap:2px;padding:4px;border-radius:99px;background:var(--hover);margin:6px 0}
.pills a{display:inline-flex;align-items:center;min-height:34px;padding:0 14px;border-radius:99px;color:var(--sub);text-decoration:none;font-size:13px;font-weight:600}
.pills a:hover{background:#dfdfdf}.pills a.on{background:#fff;color:var(--ink);font-weight:700}
input,select,textarea{font:inherit;color:var(--text);background:var(--card);border:1px solid var(--strong);border-radius:12px;min-height:42px;padding:0 14px}
input:hover,select:hover{border-color:#b5b5b5}input,select,label{max-width:100%}.db-area>div{min-width:0}input[type=checkbox]{min-height:0;width:18px;height:18px;padding:0}input[type=search]{width:min(320px,100%);border-radius:99px}select{max-width:320px}
label{display:inline-flex;flex-direction:column;gap:5px;margin:0 10px 12px 0;font-size:13px;font-weight:700;color:var(--ink);vertical-align:bottom}label input,label select{font-size:15px;font-weight:400}
label.tick{flex-direction:row;align-items:center;gap:6px;font-size:15px;font-weight:400}label.tick input{margin:0}
form button,form .btn{vertical-align:bottom;margin-bottom:12px}.bar-form{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:8px 0}.bar-form button{margin:0}
.w{overflow:auto;max-height:calc(100vh - 220px);background:var(--card);border:1px solid var(--line);border-radius:16px}section .w{max-height:none}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
td,th{padding:10px 16px;text-align:left;vertical-align:top;border-bottom:1px solid #f0f0f0}tbody tr:last-child>*{border-bottom:0}
td{max-width:340px;overflow-wrap:break-word}td.num{text-align:right;white-space:nowrap}td.tight{white-space:nowrap}
thead th{position:sticky;top:0;z-index:1;background:var(--card);color:var(--sub);font-size:13px;font-weight:700;white-space:nowrap;border-bottom:1px solid var(--line)}th small{display:block;font-size:11px}
.raw td{white-space:nowrap;max-width:280px;overflow:hidden;text-overflow:ellipsis}.actions{display:flex;gap:6px;flex-wrap:wrap}
tr[data-href]{cursor:pointer}tbody tr:hover{background:var(--tint)}.none{color:var(--muted);font-style:normal}.empty{color:var(--muted)}
small{color:var(--muted);font-weight:400}
.meter{display:inline-flex;align-items:center;gap:10px;white-space:nowrap}.meter .bar{margin:0}.pct{display:inline-block;width:4ch;text-align:right}td.num:has(.meter){text-align:left}
.bar{display:inline-block;width:120px;height:8px;border-radius:99px;background:var(--hover);overflow:hidden;vertical-align:middle;margin-right:8px}
.bar i{display:block;height:100%;background:var(--teal)}.bar.low i{background:#b3631a}.stat .bar{width:100%;margin:4px 0}
.badge{display:inline-block;padding:1px 10px;border-radius:99px;background:var(--fill);font-size:12px;font-weight:700;color:var(--sub);vertical-align:middle;white-space:nowrap}
.badge.good{background:var(--good-soft);color:var(--good)}.badge.warn{background:var(--warn-soft);color:var(--warn)}.badge.bad{background:var(--bad-soft);color:var(--bad)}
.banner{padding:14px 18px;border-radius:14px;margin:12px 0;background:var(--fill)}.banner b{font-size:16px}
.banner.good{background:var(--good-soft);color:var(--good)}.banner.warn{background:var(--warn-soft);color:var(--warn)}.banner.bad{background:var(--bad-soft);color:var(--bad)}
.compare{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px;margin:12px 0}.compare>div{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:12px 18px;min-width:0}.compare>div.after{border:2px solid var(--accent)}
.compare table td,.compare table th{padding:6px 0}.compare h3{margin:0 0 6px}
dl{display:grid;grid-template-columns:minmax(150px,220px) 1fr;margin:12px 0;background:var(--card);border:1px solid var(--line);border-radius:16px;overflow:hidden}
dt,dd{margin:0;padding:10px 16px;border-bottom:1px solid #f0f0f0;min-width:0;overflow-wrap:anywhere}dt{font-weight:700}dt small{display:block;font-size:11px}dt:last-of-type,dd:last-of-type{border-bottom:0}
pre{margin:0;font:13px/1.5 ui-monospace,Menlo,monospace;white-space:pre-wrap;overflow-wrap:anywhere;max-height:320px;overflow:auto}
details summary{cursor:pointer;font-weight:700;min-height:32px;display:list-item}
ul,ol{padding-left:20px}li{margin-bottom:8px;overflow-wrap:anywhere}
.forms{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:14px}.forms h3{margin:0 0 10px}
.shade{position:fixed;inset:0;background:rgba(19,19,19,.32);z-index:5}
.drawer{position:fixed;top:0;right:0;bottom:0;width:min(460px,100%);overflow:auto;background:#fff;z-index:6;padding:22px 26px}
.drawer-head{display:flex;align-items:flex-start;gap:12px;margin-bottom:14px}.drawer-head>div{margin-right:auto}.drawer h2{font-size:24px}
.close{display:grid;place-items:center;width:42px;height:42px;border-radius:99px;background:var(--fill);color:var(--ink);text-decoration:none;font-size:22px}
.drawer .card{border:0;padding:0}.drawer h3{display:none}.drawer label{display:flex;margin-right:0}.drawer select{max-width:100%}.drawer form button{width:100%;margin-top:6px}.drawer form button,.forms button{background:var(--ink);border-color:var(--ink);color:#fff}.drawer form button:hover,.forms button:hover{background:var(--ink);filter:brightness(1.3)}
#courses td:nth-child(2){min-width:210px}
.db-area{display:grid;grid-template-columns:240px minmax(0,1fr);gap:16px;align-items:start}
.tables{padding:10px;max-height:calc(100vh - 150px);overflow:auto;position:sticky;top:0}.tables input{width:100%;margin:4px 0 6px}
.tables summary{padding:5px 8px}.t{display:flex;justify-content:space-between;gap:8px;padding:5px 8px 5px 16px;color:inherit;text-decoration:none;border-radius:8px;overflow-wrap:anywhere;font-size:13px}
.t[hidden]{display:none}.t:hover{background:var(--fill)}.t.on{background:var(--tint);color:var(--link);font-weight:700}
.map .sub{max-width:none}.frame{cursor:move}.frame:hover .schema{stroke:#9aa3b5}
.map.full{position:fixed;inset:0;z-index:8;display:flex;flex-direction:column;overflow:hidden;background:var(--page);padding:10px 14px}.map.full>h2,.map.full>.pills,.map.full>.sub{display:none}.map.full .stage{flex:1;min-height:0}.map.full #graph{height:100%;min-height:0}
.tools{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:10px}.tools input,.tools button{margin:0}
.key{display:inline-flex;align-items:center;gap:6px;color:var(--muted);font-size:12px}.stage{position:relative}
#graph{display:block;width:100%;height:calc(100vh - 260px);min-height:420px;background:var(--card);border:1px solid var(--line);border-radius:16px;cursor:grab;touch-action:none;user-select:none}
.schema{fill:var(--page);stroke:var(--line)}.schema-name{font-size:16px;font-weight:700;fill:var(--text)}
.node{cursor:pointer}.node rect{fill:var(--card);stroke:#c3c9d6}.node text{font-size:12px;fill:var(--text)}.node .rows{text-anchor:end;fill:var(--muted);font-size:11px}
.empty-table text{fill:var(--muted)}.node:hover rect,.node:focus-visible rect{stroke:var(--accent);stroke-width:2}
.edge{fill:none;stroke:#3b5bdb;stroke-width:1.5;opacity:.8;vector-effect:non-scaling-stroke}.edge.declared{stroke:#0b7a52;stroke-dasharray:6 3}.key .edge{opacity:1}#over{pointer-events:none}.peeking path.edge{opacity:.12}.peeking path.edge.hover{opacity:1;stroke-width:2.8}
.picking .node{opacity:.25}.picking .node.on{opacity:1}.picking .node.picked rect{fill:var(--tint);stroke:var(--accent);stroke-width:2}
.picking path.edge{opacity:.05}.picking path.edge.on{opacity:1;stroke-width:2}.edge.quiet,.picking path.edge.quiet:not(.on){opacity:0}
#info{position:absolute;top:10px;right:10px;width:260px;max-height:calc(100% - 20px);overflow:auto;box-shadow:0 4px 18px rgba(20,30,60,.12)}#info h3{margin:0;font-size:14px;overflow-wrap:anywhere}#info h4{margin:12px 0 4px;font-size:12px;color:var(--muted)}#info p{margin:2px 0 6px}#info ul{list-style:none;padding:0;margin:0}#info li{margin:0}
button.plain{background:none;border:0;padding:2px 0;margin:0;min-height:0;color:var(--link);font-weight:400;text-align:left;overflow-wrap:anywhere;white-space:normal}
.skip{position:absolute;left:-999px}.skip:focus{left:8px;top:8px;z-index:7;background:var(--card);padding:6px 10px}
/* Adobe patterns: status dots, one accent action per screen, quiet repeat actions */
.badge{display:inline-flex;align-items:center;gap:6px;font-weight:500}.badge::before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor}
.stat .btn.small,.actions .btn.small{border:0;background:none;color:var(--link);padding:0;min-height:0;font-weight:600;text-decoration:underline;text-underline-offset:3px}
.stat .btn.small:hover,.actions .btn.small:hover{background:none;text-decoration-thickness:2px}
.head .btn:not(.primary){background:transparent;border-color:#c9ccd3}
.drawer form button,.drawer form button:hover,.forms button,.forms button:hover{background:var(--accent);border-color:var(--accent);color:#fff}.drawer .btn.cancel{margin:0 0 12px 8px;min-height:42px;vertical-align:bottom}
.drawer{box-shadow:-12px 0 32px rgba(20,30,60,.18)}
.clip{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;max-width:48ch}
td form button{min-height:30px;font-size:13px;padding:0 14px;border-color:#c9ccd3;background:transparent;color:var(--text)}td form button:hover{background:var(--fill)}
/* design additions: side menu, student summary, profile header, course colours, coverage total, schema cards, empty changes */
.side a{gap:10px}.side a svg{flex:none;order:-1}.side a[aria-current]{background:var(--tint);color:var(--link)}.side .group{padding:12px 14px 2px;font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#757575}
.h0{--c:#3236a8;--s:#e7e9fb}.h1{--c:#1f6b61;--s:#e3f3f0}.h2{--c:#7a430d;--s:#fef0dc}.h3{--c:#9a2464;--s:#fbe7f1}.h4{--c:#1d5a96;--s:#e6f1fb}
.chip-hue{display:inline-block;padding:1px 10px;border-radius:7px;background:var(--s);color:var(--c);font-size:12px;font-weight:700;white-space:nowrap}
.avatar{display:inline-grid;place-items:center;width:30px;height:30px;margin-right:10px;border-radius:50%;vertical-align:middle;background:var(--s);color:var(--c);font-size:11px;font-weight:700}
.avatar.large{width:64px;height:64px;margin:0;border-radius:18px;font-size:20px;flex:none}td:has(.avatar){white-space:nowrap}
.summary{display:grid;grid-template-columns:200px 1fr 1fr;gap:12px;margin:0 0 14px}.stat b.big{font-size:34px}.chart>span{font-size:13px;color:var(--muted)}
.cols{display:flex;gap:14px;align-items:flex-end;margin-top:6px}.cols>div{flex:1;text-align:center;font-size:11px;color:var(--muted)}.cols b{display:block;color:var(--ink)}.cols i{display:block;margin:2px 0;border-radius:5px;background:var(--accent)}.cols i.teal{background:var(--teal)}
.hero{display:flex;flex-wrap:wrap;gap:22px;align-items:center;margin:12px 0;background:linear-gradient(110deg,var(--tint),var(--card) 60%)}.hero .goal{flex:1;min-width:180px}.hero .score{align-items:center}
.ring{width:84px;height:84px;flex:none}.ring circle{fill:none;stroke:#e6e6ef;stroke-width:3.4}.ring .fill{stroke:var(--accent);stroke-linecap:round}.ring text{text-anchor:middle;font-size:9px;font-weight:800;fill:var(--ink)}.ring .under{font-size:4.5px;font-weight:400;fill:var(--muted)}
.edge-hue{border-left:4px solid var(--c);padding-left:10px}.boxed{display:inline-block;min-width:34px;text-align:center;border:1px solid var(--strong);border-radius:8px;font-weight:700}
.total{display:flex;gap:18px;align-items:center;margin:8px 0}.total .ring circle{stroke:var(--warn-soft);stroke-width:4}.total .ring .fill{stroke:var(--teal)}.total b{display:block;font-size:18px;color:var(--ink)}
.stat[data-tone]{border-top:4px solid var(--strong)}.stat[data-tone=good]{border-top-color:var(--teal)}.stat[data-tone=warn]{border-top-color:#b3631a}
.schemas{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:12px}.schemas .card{border-top:4px solid var(--c)}.schemas b{display:block;font-size:17px;color:var(--ink)}.schemas small{font-size:13px}.schemas b+small{display:block;min-height:20px}.schemas strong{font-size:26px;color:var(--ink)}.schemas .bar{display:block;width:100%;margin:2px 0 0}.schemas .bar i{background:var(--c)}
.nothing{text-align:center;padding:34px 20px}.nothing h3{margin:12px 0 4px}.nothing p{margin:0 auto 22px;color:var(--muted)}.nothing ol{display:flex;flex-wrap:wrap;justify-content:center;gap:26px;list-style:none;padding:0;margin:0}.nothing li{width:190px;margin:0}.nothing li i{display:grid;place-items:center;width:34px;height:34px;margin:0 auto 6px;border-radius:50%;background:var(--tint);color:var(--link);font-style:normal;font-weight:800}.nothing li b,.nothing li small{display:block;color:var(--ink)}.nothing li small{color:var(--muted);font-size:13px}
@media (max-width:1000px){.summary{grid-template-columns:1fr}}
/* add a course: one column, two on wide screens (details on the left, syllabus and topics on the right) */
.page:has(.course-form){max-width:1600px}.course-form{display:grid;gap:14px;align-items:start;margin-top:6px}.course-form .col{display:grid;gap:14px;min-width:0}@media (min-width:1150px){.course-form{grid-template-columns:repeat(2,minmax(0,1fr))}.course-form .course-actions{grid-column:1/-1}}.course-form .card{min-width:0;scroll-margin-top:8px}.course-form h3{margin:0 0 10px}
.course-form h3+.hint{margin:-4px 0 14px}.hint{color:var(--muted);font-size:14px;max-width:75ch}
.fields{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:12px 14px}.s3{grid-column:span 3}.s6{grid-column:span 6}.s9{grid-column:span 9}.s12{grid-column:span 12}
.course-form label:not(.tick){display:flex;margin:0}.course-form .fields input:not([type=checkbox]),#topic-list input,.course-form select,.course-form textarea{width:100%;max-width:none}
.course-form textarea{padding:10px 14px;resize:vertical}.course-form .card>label{margin-top:12px}
.course-form fieldset{border:0;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:4px 18px}.course-form legend{padding:0;margin-bottom:6px;font-size:13px;font-weight:700;color:var(--ink)}.course-form .tick{margin:0}
.course-form .w{max-height:none}.course-form th{position:static}.course-form td input:not([type=checkbox]){width:100%}.course-form [data-programmes] td+td{width:110px}#topic-list{display:grid;gap:8px}
.not-needed{display:none;margin:0;color:var(--muted)}
.course-form:has([name=category] option:checked:is([value=DE],[value=OE],[value=HSS])):not(:has([data-programmes] input:checked)) [data-programmes]>:is(.w,.hint){display:none}
.course-form:has([name=category] option:checked:is([value=DE],[value=OE],[value=HSS])):not(:has([data-programmes] input:checked)) .not-needed{display:block}
.suggest{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:0 0 12px}
.course-form .course-actions{z-index:3;max-width:none;position:sticky;bottom:-40px;align-items:center;margin:0;padding:12px 0;background:var(--page);border-top:1px solid var(--line)}.course-form button,.course-form .btn{margin:0}.course-actions small{margin-left:8px;color:var(--muted)}
@media (max-width:760px){.fields>*{grid-column:span 12}.fields>.s3{grid-column:span 6}.course-form .course-actions{bottom:0}}
@media (max-width:760px){.side .group{display:none}body{display:block;height:auto}.top{flex-wrap:wrap;height:auto;padding:10px 14px}.shell{display:block}.side{flex-direction:row;width:auto;overflow-x:auto;padding:0 12px 10px}.side a{white-space:nowrap}.side .last{margin-top:0}
  main{margin:0 8px 8px;padding:16px}.db-area{grid-template-columns:minmax(0,1fr)}.pills{border-radius:18px}.forms .card{min-width:0}.tables{position:static;max-height:32vh}.forms{grid-template-columns:minmax(0,1fr)}dl{grid-template-columns:1fr}#graph{height:62vh;min-height:360px}#info{position:static;width:auto;max-height:260px;margin-top:8px}}
`;
