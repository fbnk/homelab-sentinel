// Variables used by Scriptable.
// These must be at the very top of the file. Do not edit.
// icon-color: cyan; icon-glyph: server;
// Homelab Sentinel OSS — Scriptable preview, API schema v1.
// Local OFL wordmark outlines; no dependencies, hard-coded deployment URLs or tokens.

const KEY = "homelab-sentinel-oss.widget.v1";
const VERSION = "dev6";
const C = {bg:"#101521",panel:"#181F2B",line:"#283343",text:"#EEF2F8",
  muted:"#98A5B9",good:"#78DB8A",bad:"#FF727D",warn:"#FFB000",unknown:"#8993A3",
  cpu:"#72A5FF",ram:"#AA91FF"};
const PALETTE = ["#00FFFF","#FFB000","#A78BFA","#74D99A"];
const HOST = /^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$/;
const HEX = /^#[a-fA-F0-9]{6}$/;
const TOKEN = /^[a-f0-9]{64}$/;
const obj = x => x !== null && typeof x === "object" && !Array.isArray(x);
const own = (x,k) => Object.prototype.hasOwnProperty.call(x,k);
const pct = x => typeof x === "number" && Number.isFinite(x) && x>=0 && x<=100;
const uint = x => Number.isSafeInteger(x) && x>=0;

function origin(value) {
  // Restrict to a DNS hostname and optional port; no credentials, paths,
  // query, fragment, IP literal, URL escapes or redirects.
  if (typeof value !== "string") return null;
  const match=/^https:\/\/([a-z0-9-]+(?:\.[a-z0-9-]+)+)(?::([0-9]{1,5}))?\/?$/i.exec(value.trim());
  if (!match || match[1].length>253 || match[1].split(".").some(
    p=>p.length>63||p.startsWith("-")||p.endsWith("-")) ||
    !/[a-z]/i.test(match[1].split(".").pop()) ||
    (match[2] && (+match[2]<1||+match[2]>65535))) return null;
  return "https://"+match[1].toLowerCase()+(match[2]?":"+Number(match[2]):"");
}
function settings(value) {
  if (!obj(value) || !origin(value.origin) || typeof value.token!=="string" ||
      !TOKEN.test(value.token) || typeof value.color!=="string" || !HEX.test(value.color))
    throw Error("Invalid configuration");
  return {origin:origin(value.origin),token:value.token,color:value.color,
    lang:value.lang==="de"?"de":"en"};
}
function mapChecks(value,limit) {
  if (!obj(value) || Object.keys(value).length>limit) throw Error("Invalid response");
  const entries=Object.entries(value);
  if (!entries.every(([k,v])=>/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(k) &&
      (v===null||typeof v==="boolean"))) throw Error("Invalid response");
  return entries;
}
function history(value) {
  if (!Array.isArray(value)||![0,49].includes(value.length)) throw Error("Invalid history");
  if (!value.every((p,i)=>Array.isArray(p)&&p.length===2&&uint(p[0])&&
    p[0]%1800===0&&(i===0||p[0]===value[i-1][0]+1800)&&(p[1]===null||pct(p[1]))))
    throw Error("Invalid history");
  return value.map(p=>p[1]);
}
function model(payload,now=Math.floor(Date.now()/1000)) {
  if (!obj(payload)||payload.schema_version!==1||!uint(payload.generated_at)||
      payload.generated_at>now+30||now-payload.generated_at>120||!obj(payload.hosts))
    throw Error("Invalid or outdated response");
  const pairs=Object.entries(payload.hosts);
  if (!pairs.length||pairs.length>32) throw Error("Invalid host list");
  const hosts=pairs.map(([name,r])=>{
    if (!HOST.test(name)||!obj(r)||!["fresh","stale","unknown"].includes(r.state))
      throw Error("Invalid response");
    if (r.state==="unknown") return {name,state:"unknown",data:null,age:null};
    const d=r.data;
    if (!obj(d)||d.schema_version!==1||d.host!==name||!uint(d.generated_at)||
        !uint(r.received_at)||!uint(r.age_seconds)||!obj(d.metrics)||!obj(d.history)||
        d.generated_at>now+30||r.received_at>now+30) throw Error("Invalid snapshot");
    const m=d.metrics;
    for(const k of ["cpu_pct","ram_pct","disk_pct"])
      if(m[k]!==null&&!pct(m[k])) throw Error("Invalid metric");
    for(const k of ["ram_total_bytes","disk_free_bytes","uptime_seconds"])
      if(m[k]!==null&&!uint(m[k])) throw Error("Invalid metric");
    const age=Math.max(r.age_seconds,now-d.generated_at,now-r.received_at,0);
    return {name,state:r.state==="stale"||age>540?"stale":"fresh",age,
      data:{metrics:m,cpu:history(d.history.cpu),ram:history(d.history.ram),
        containers:mapChecks(d.containers,256),targets:mapChecks(d.targets,64),
        recovery:obj(d.recovery)?d.recovery:null}};
  });
  const dns=payload.dns;
  if (dns!==null&&(!obj(dns)||!["healthy","degraded","unknown"].includes(dns.state)||
    (dns.owner!==null&&!hosts.some(h=>h.name===dns.owner)))) throw Error("Invalid DNS");
  return {hosts,dns,at:payload.generated_at};
}
function counts(entries) {
  return {ok:entries.filter(e=>e[1]===true).length,total:entries.length,
    bad:entries.filter(e=>e[1]===false).length,unknown:entries.filter(e=>e[1]===null).length};
}
function health(host) {
  if(host.state!=="fresh") return host.state;
  const all=counts([...host.data.containers,...host.data.targets]);
  const r=host.data.recovery;
  const rs=r?["storage_status","backup_status","timer_status","monitor_status",
    "freshness_status","integrity_status"].map(k=>r[k]):[];
  return all.bad||rs.some(v=>["error","warning","budget-exceeded"].includes(v))?"degraded":
    all.unknown||rs.some(v=>v!=="ok"&&v!=="running")?"partial":"fresh";
}
function graphPoints(values,w,h) {
  const valid=values.filter(pct);
  if(!valid.length)return [];
  const min=Math.min(...valid),max=Math.max(...valid);
  const span=Math.max(1,max-min),mid=(max+min)/2;
  const groups=[];let group=[];
  values.forEach((v,i)=>{
    if(!pct(v)){if(group.length)groups.push(group);group=[];return;}
    group.push([2+i/Math.max(1,values.length-1)*(w-4),
      h/2-(v-mid)/span*(h-5)]);
  });
  if(group.length)groups.push(group);
  return groups;
}
const de={ONLINE:"ONLINE",STALE:"VERALTET",UNKNOWN:"UNBEKANNT",DEGRADED:"STÖRUNG",
  PARTIAL:"TEILWEISE",OFFLINE:"KEINE API",CONTAINERS:"CONTAINER",TARGETS:"PRÜFUNGEN",
  SERVICES:"DIENSTE",RECOVERY:"BACKUP",HEALTHY:"GESUND",DNS:"DNS",
  "Read only":"Nur Lesen","No history":"Kein Verlauf","No snapshot":"Keine Daten",
  "Last snapshot":"Letzte Meldung","API unavailable":"API nicht erreichbar",
  "Run setup in Scriptable":"In Scriptable einrichten","free":"frei","more":"weitere",
  "Select host via widget parameter":"Host per Widget-Parameter wählen"};
const tr=(s,l)=>l==="de"?(de[s]||s):s;
function stateInfo(state,l) {
  const x={fresh:["ONLINE",C.good],stale:["STALE",C.bad],unknown:["UNKNOWN",C.unknown],
    degraded:["DEGRADED",C.warn],partial:["PARTIAL",C.warn],offline:["OFFLINE",C.bad]}[state];
  return {label:tr(x[0],l),color:x[1]};
}
const formatPct=x=>pct(x)?Math.round(x)+"%":"—";
const duration=x=>!uint(x)?"—":x<60?x+"s":x<3600?Math.floor(x/60)+"m":
  x<86400?Math.floor(x/3600)+"h "+Math.floor(x%3600/60)+"m":
  Math.floor(x/86400)+"d "+Math.floor(x%86400/3600)+"h";
const gib=x=>uint(x)?(x/1073741824).toFixed(x<10737418240?1:0)+" GiB":"—";
const color=v=>new Color(v);
function txt(parent,value,size=12,tone=C.text,bold=false) {
  const t=parent.addText(String(value));
  t.font=bold?Font.semiboldSystemFont(size):Font.systemFont(size);
  t.textColor=color(tone);t.lineLimit=1;t.minimumScaleFactor=0.65;return t;
}
// Local wordmark outlines derived from the upstream Orbitron regular default instance.
// Original font blob: 1fc54ce7116a6ec549f37358466bcc92f9a72c33; license blob: 91ede459e18c22d3f2ba7c27d925b49cc945abe4.
// Derived outline data is under SIL OFL 1.1, not the application code license.
// No font download, external service, or font installation is used at runtime.
/*
Copyright 2018 The Orbitron Project Authors (https://github.com/theleagueof/orbitron), with Reserved Font Name: "Orbitron"

This Font Software is licensed under the SIL Open Font License, Version 1.1.
This license is copied below, and is also available with a FAQ at:
http://scripts.sil.org/OFL


-----------------------------------------------------------
SIL OPEN FONT LICENSE Version 1.1 - 26 February 2007
-----------------------------------------------------------

PREAMBLE
The goals of the Open Font License (OFL) are to stimulate worldwide
development of collaborative font projects, to support the font creation
efforts of academic and linguistic communities, and to provide a free and
open framework in which fonts may be shared and improved in partnership
with others.

The OFL allows the licensed fonts to be used, studied, modified and
redistributed freely as long as they are not sold by themselves. The
fonts, including any derivative works, can be bundled, embedded, 
redistributed and/or sold with any software provided that any reserved
names are not used by derivative works. The fonts and derivatives,
however, cannot be released under any other type of license. The
requirement for fonts to remain under this license does not apply
to any document created using the fonts or their derivatives.

DEFINITIONS
"Font Software" refers to the set of files released by the Copyright
Holder(s) under this license and clearly marked as such. This may
include source files, build scripts and documentation.

"Reserved Font Name" refers to any names specified as such after the
copyright statement(s).

"Original Version" refers to the collection of Font Software components as
distributed by the Copyright Holder(s).

"Modified Version" refers to any derivative made by adding to, deleting,
or substituting -- in part or in whole -- any of the components of the
Original Version, by changing formats or by porting the Font Software to a
new environment.

"Author" refers to any designer, engineer, programmer, technical
writer or other person who contributed to the Font Software.

PERMISSION & CONDITIONS
Permission is hereby granted, free of charge, to any person obtaining
a copy of the Font Software, to use, study, copy, merge, embed, modify,
redistribute, and sell modified and unmodified copies of the Font
Software, subject to the following conditions:

1) Neither the Font Software nor any of its individual components,
in Original or Modified Versions, may be sold by itself.

2) Original or Modified Versions of the Font Software may be bundled,
redistributed and/or sold with any software, provided that each copy
contains the above copyright notice and this license. These can be
included either as stand-alone text files, human-readable headers or
in the appropriate machine-readable metadata fields within text or
binary files as long as those fields can be easily viewed by the user.

3) No Modified Version of the Font Software may use the Reserved Font
Name(s) unless explicit written permission is granted by the corresponding
Copyright Holder. This restriction only applies to the primary font name as
presented to the users.

4) The name(s) of the Copyright Holder(s) or the Author(s) of the Font
Software shall not be used to promote, endorse or advertise any
Modified Version, except to acknowledge the contribution(s) of the
Copyright Holder(s) and the Author(s) or with their explicit written
permission.

5) The Font Software, modified or unmodified, in part or in whole,
must be distributed entirely under this license, and must not be
distributed under any other license. The requirement for fonts to
remain under this license does not apply to any document created
using the Font Software.

TERMINATION
This license becomes null and void if any of the above conditions are
not met.

DISCLAIMER
THE FONT SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO ANY WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT
OF COPYRIGHT, PATENT, TRADEMARK, OR OTHER RIGHT. IN NO EVENT SHALL THE
COPYRIGHT HOLDER BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY,
INCLUDING ANY GENERAL, SPECIAL, INDIRECT, INCIDENTAL, OR CONSEQUENTIAL
DAMAGES, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
FROM, OUT OF THE USE OR INABILITY TO USE THE FONT SOFTWARE OR FROM
OTHER DEALINGS IN THE FONT SOFTWARE.
*/
const WORDMARK_UNITS = 1000;
const WORDMARK_GLYPHS = {"0":[834,[["M",178,0],["Q",116.5,16.5,144,0],["Q",73,60.5,89,33],["Q",57,121,57,88],["L",57,598],["Q",73,659.5,57,632],["Q",116.5,703.5,89,687],["Q",178,720,144,720],["L",663,720],["Q",723.5,703.5,696,720],["Q",767.5,659.5,751,687],["Q",784,598,784,632],["L",784,121],["Q",767.5,60.5,784,88],["Q",723.5,16.5,751,33],["Q",663,0,696,0],["L",178,0],["Z"],["M",149,82],["L",149,82],["L",663,82],["Q",690.5,93.5,679,82],["Q",702,121,702,105],["L",702,538],["Z"],["M",139,181],["L",139,181],["L",691,637],["L",178,637],["Q",150.5,625.5,162,637],["Q",139,598,139,614],["Z"]]],"1":[391,[["M",219,0],["L",219,0],["L",219,628],["L",108,495],["L",1,495],["L",190,720],["L",302,720],["L",302,0],["Z"]]],"2":[830,[["M",57,0],["L",57,0],["L",57,270],["Q",73,331.5,57,304],["Q",116.5,375,89,359],["Q",178,391,144,391],["L",663,391],["Q",690.5,402.5,679,391],["Q",702,430,702,414],["L",702,599],["Q",690.5,626.5,702,615],["Q",663,638,679,638],["L",178,638],["Q",150.5,626.5,162,638],["Q",139,599,139,615],["L",139,571],["L",57,571],["L",57,599],["Q",73,660.5,57,633],["Q",116.5,704.5,89,688],["Q",178,721,144,721],["L",663,721],["Q",723.5,704.5,696,721],["Q",767.5,660.5,751,688],["Q",784,599,784,633],["L",784,430],["Q",767.5,369.5,784,397],["Q",723.5,325.5,751,342],["Q",663,309,696,309],["L",178,309],["Q",150.5,297.5,162,309],["Q",139,270,139,286],["L",139,121],["Q",150.5,93.5,139,105],["Q",178,82,162,82],["L",784,82],["L",784,0],["Z"]]],"3":[826,[["M",175,0],["Q",113.5,16.5,141,0],["Q",69.5,60.5,86,33],["Q",53,121,53,88],["L",53,137],["L",136,137],["L",136,121],["Q",147.5,93.5,136,105],["Q",175,82,159,82],["L",660,82],["Q",687.5,93.5,676,82],["Q",699,121,699,105],["L",699,288],["Q",687.5,315.5,699,304],["Q",660,327,676,327],["L",191,327],["L",191,409],["L",628,409],["Q",655.5,420.5,644,409],["Q",667,448,667,432],["L",667,599],["Q",655.5,626.5,667,615],["Q",628,638,644,638],["L",175,638],["Q",147.5,626.5,159,638],["Q",136,599,136,615],["L",136,573],["L",53,573],["L",53,599],["Q",69.5,660.5,53,633],["Q",113.5,704.5,86,688],["Q",175,721,141,721],["L",628,721],["Q",689.5,704.5,662,721],["Q",733,660.5,717,688],["Q",749,599,749,633],["L",749,448],["Q",745.5,420.5,749,434],["Q",737,396,742,407],["Q",771.5,343,762,372],["Q",781,288,781,314],["L",781,121],["Q",764.5,60.5,781,88],["Q",720.5,16.5,748,33],["Q",660,0,693,0],["L",175,0],["Z"]]],"4":[730,[["M",508,0],["L",508,0],["L",508,186],["L",6,186],["L",6,278],["L",498,721],["L",590,721],["L",590,268],["L",702,268],["L",702,186],["L",590,186],["L",590,0],["Z"],["M",111,268],["L",111,268],["L",508,268],["L",508,610],["Z"]]],"5":[830,[["M",178,0],["Q",116.5,16.5,144,0],["Q",73,60.5,89,33],["Q",57,121,57,88],["L",57,150],["L",139,150],["L",139,121],["Q",150.5,93.5,139,105],["Q",178,82,162,82],["L",663,82],["Q",690.5,93.5,679,82],["Q",702,121,702,105],["L",702,291],["Q",690.5,318.5,702,307],["Q",663,330,679,330],["L",57,330],["L",57,721],["L",784,721],["L",784,638],["L",178,638],["Q",150.5,626.5,162,638],["Q",139,599,139,615],["L",139,452],["Q",150.5,424,139,436],["Q",178,412,162,412],["L",663,412],["Q",723.5,396,696,412],["Q",767.5,352.5,751,380],["Q",784,291,784,325],["L",784,121],["Q",767.5,60.5,784,88],["Q",723.5,16.5,751,33],["Q",663,0,696,0],["L",178,0],["Z"]]],"6":[820,[["M",178,0],["Q",116.5,16.5,144,0],["Q",73,60.5,89,33],["Q",57,121,57,88],["L",57,599],["Q",73,660.5,57,633],["Q",116.5,704.5,89,688],["Q",178,721,144,721],["L",658,721],["L",658,638],["L",178,638],["Q",150.5,626.5,162,638],["Q",139,599,139,615],["L",139,455],["Q",150.5,427,139,439],["Q",178,415,162,415],["L",663,415],["Q",723.5,399,696,415],["Q",767.5,355.5,751,383],["Q",784,294,784,328],["L",784,121],["Q",767.5,60.5,784,88],["Q",723.5,16.5,751,33],["Q",663,0,696,0],["L",178,0],["Z"],["M",178,82],["L",663,82],["Q",690.5,93.5,679,82],["Q",702,121,702,105],["L",702,294],["Q",690.5,321.5,702,310],["Q",663,333,679,333],["L",139,333],["L",139,121],["Q",150.5,93.5,139,105],["Q",178,82,162,82],["Z"]]],"7":[660,[["M",522,0],["L",522,0],["L",522,599],["Q",510.5,626.5,522,615],["Q",483,638,499,638],["L",3,638],["L",3,721],["L",483,721],["Q",543.5,704.5,516,721],["Q",587.5,660.5,571,688],["Q",604,599,604,633],["L",604,0],["Z"]]],"8":[834,[["M",178,0],["Q",116.5,16.5,144,0],["Q",73,60.5,89,33],["Q",57,121,57,88],["L",57,291],["Q",65,331.5,57,311],["Q",87,371,73,352],["Q",65,411,73,390],["Q",57,452,57,432],["L",57,599],["Q",73,660.5,57,633],["Q",116.5,704.5,89,688],["Q",178,721,144,721],["L",663,721],["Q",715.5,706.5,691,721],["Q",758.5,668.5,740,692],["Q",784,619,777,645],["L",784,452],["Q",754,371,784,412],["Q",784,291,784,332],["L",784,121],["Q",767.5,60.5,784,88],["Q",723.5,16.5,751,33],["Q",663,0,696,0],["L",178,0],["Z"],["M",178,82],["L",178,82],["L",663,82],["Q",690.5,93.5,679,82],["Q",702,121,702,105],["L",702,291],["Q",690.5,318.5,702,307],["Q",663,330,679,330],["L",178,330],["Q",150.5,318.5,162,330],["Q",139,291,139,307],["L",139,121],["Q",150.5,93.5,139,105],["Q",178,82,162,82],["Z"],["M",178,401],["L",178,401],["L",663,401],["Q",690.5,412.5,679,401],["Q",702,440,702,424],["L",702,598],["Q",690.5,625.5,702,614],["Q",663,637,679,637],["L",178,637],["Q",150.5,625.5,162,637],["Q",139,598,139,614],["L",139,440],["Q",150.5,412.5,139,424],["Q",178,401,162,401],["Z"]]],"9":[828,[["M",173,0],["Q",123.5,10.5,147,0],["Q",83,39.5,100,21],["Q",58,82,66,58],["L",658,82],["Q",685.5,93.5,674,82],["Q",697,121,697,105],["L",697,266],["Q",685.5,293.5,697,282],["Q",658,305,674,305],["L",173,305],["Q",111.5,321.5,139,305],["Q",67.5,365.5,84,338],["Q",51,426,51,393],["L",51,599],["Q",67.5,660.5,51,633],["Q",111.5,704.5,84,688],["Q",173,721,139,721],["L",658,721],["Q",718.5,704.5,691,721],["Q",762.5,660.5,746,688],["Q",779,599,779,633],["L",779,121],["Q",762.5,60.5,779,88],["Q",718.5,16.5,746,33],["Q",658,0,691,0],["L",173,0],["Z"],["M",173,387],["L",173,387],["L",697,387],["L",697,599],["Q",685.5,626.5,697,615],["Q",658,638,674,638],["L",173,638],["Q",145.5,626.5,157,638],["Q",134,599,134,615],["L",134,426],["Q",145.5,398.5,134,410],["Q",173,387,157,387],["Z"]]],"A":[836,[["M",58,0],["L",58,600],["Q",74,660.5,58,633],["Q",117.5,704,90,688],["Q",178,720,145,720],["L",658,720],["Q",718.5,704,691,720],["Q",762,660.5,746,688],["Q",778,600,778,633],["L",778,0],["L",697,0],["L",697,263],["L",139,263],["L",139,0],["L",58,0],["Z"],["M",139,344],["L",697,344],["L",697,600],["Q",685.5,627.5,697,616],["Q",658,639,674,639],["L",178,639],["Q",150.5,627.5,162,639],["Q",139,600,139,616],["L",139,344],["Z"]]],"B":[832,[["M",59,0],["L",59,720],["L",628,720],["Q",688.5,704,661,720],["Q",732,660.5,716,688],["Q",748,600,748,633],["L",748,447],["Q",744.5,419.5,748,433],["Q",735,394,741,406],["Q",768,337,757,361],["Q",779,288,779,313],["L",779,120],["Q",763,59.5,779,87],["Q",719.5,16,747,32],["Q",659,0,692,0],["L",59,0],["Z"],["M",179,81],["L",659,81],["Q",686.5,92.5,675,81],["Q",698,120,698,104],["L",698,288],["Q",686.5,315.5,698,304],["Q",659,327,675,327],["L",179,327],["Q",151.5,315.5,163,327],["Q",140,288,140,304],["L",140,120],["Q",151.5,92.5,140,104],["Q",179,81,163,81],["Z"],["M",179,408],["L",628,408],["Q",655,419.5,644,408],["Q",666,447,666,431],["L",666,600],["Q",655,627.5,666,616],["Q",628,639,644,639],["L",179,639],["Q",151.5,627.5,163,639],["Q",140,600,140,616],["L",140,447],["Q",151.5,419.5,140,431],["Q",179,408,163,408],["Z"]]],"C":[822,[["M",176,0],["Q",115.5,16,143,0],["Q",72,59.5,88,32],["Q",56,120,56,87],["L",56,600],["Q",72,660.5,56,633],["Q",115.5,704,88,688],["Q",176,720,143,720],["L",774,720],["L",774,639],["L",176,639],["Q",148.5,627.5,160,639],["Q",137,600,137,616],["L",137,120],["Q",148.5,92.5,137,104],["Q",176,81,160,81],["L",774,81],["L",774,0],["Z"]]],"D":[834,[["M",58,0],["L",58,720],["L",658,720],["Q",718.5,704,691,720],["Q",762,660.5,746,688],["Q",778,600,778,633],["L",778,120],["Q",762,59.5,778,87],["Q",718.5,16,746,32],["Q",658,0,691,0],["Z"],["M",178,81],["L",658,81],["Q",685.5,92.5,674,81],["Q",697,120,697,104],["L",697,600],["Q",685.5,627.5,697,616],["Q",658,639,674,639],["L",178,639],["Q",150.5,627.5,162,639],["Q",139,600,139,616],["L",139,120],["Q",150.5,92.5,139,104],["Q",178,81,162,81],["Z"]]],"E":[766,[["M",58,0],["L",58,720],["L",715,720],["L",715,639],["L",139,639],["L",139,401],["L",602,401],["L",602,319],["L",139,319],["L",139,81],["L",715,81],["L",715,0],["Z"]]],"F":[723,[["M",58,0],["L",58,720],["L",715,720],["L",715,639],["L",139,639],["L",139,401],["L",602,401],["L",602,319],["L",139,319],["L",139,0],["Z"]]],"G":[830,[["M",176,0],["Q",115.5,16,143,0],["Q",72,59.5,88,32],["Q",56,120,56,87],["L",56,600],["Q",72,660.5,56,633],["Q",115.5,704,88,688],["Q",176,720,143,720],["L",656,720],["Q",716.5,704,689,720],["Q",760,660.5,744,688],["Q",776,600,776,633],["L",776,571],["L",695,571],["L",695,600],["Q",683.5,627.5,695,616],["Q",656,639,672,639],["L",176,639],["Q",148.5,627.5,160,639],["Q",137,600,137,616],["L",137,120],["Q",148.5,92.5,137,104],["Q",176,81,160,81],["L",656,81],["Q",683.5,92.5,672,81],["Q",695,120,695,104],["L",695,298],["L",517,298],["L",517,380],["L",776,380],["L",776,120],["Q",760,59.5,776,87],["Q",716.5,16,744,32],["Q",656,0,689,0],["Z"]]],"H":[851,[["M",57,0],["L",57,720],["L",138,720],["L",138,401],["L",713,401],["L",713,720],["L",795,720],["L",795,0],["L",713,0],["L",713,319],["L",138,319],["L",138,0],["Z"]]],"I":[214,[["M",66,0],["L",66,720],["L",148,720],["L",148,0],["Z"]]],"J":[780,[["M",124,0],["Q",63.5,16,91,0],["Q",20,59.5,36,32],["Q",4,120,4,87],["L",4,177],["L",85,177],["L",85,120],["Q",96.5,92.5,85,104],["Q",124,81,108,81],["L",604,81],["Q",631.5,92.5,620,81],["Q",643,120,643,104],["L",643,720],["L",724,720],["L",724,120],["Q",708,59.5,724,87],["Q",664.5,16,692,32],["Q",604,0,637,0],["Z"]]],"K":[797,[["M",57,0],["L",57,720],["L",139,720],["L",139,401],["L",371,401],["L",639,720],["L",743,720],["L",743,719],["L",442,360],["L",744,1],["L",744,0],["L",639,0],["L",371,319],["L",139,319],["L",139,0],["Z"]]],"L":[779,[["M",57,0],["L",57,721],["L",138,721],["L",138,81],["L",777,81],["L",777,0],["Z"]]],"M":[928,[["M",56,0],["L",56,720],["L",167,720],["L",466,364],["L",765,720],["L",876,720],["L",876,0],["L",795,0],["L",795,628],["L",466,237],["L",137,628],["L",137,0],["Z"]]],"N":[832,[["M",56,0],["L",56,720],["L",167,720],["L",695,92],["L",695,720],["L",776,720],["L",776,0],["L",665,0],["L",137,628],["L",137,0],["Z"]]],"O":[828,[["M",174,0],["Q",113.5,16,141,0],["Q",70,59.5,86,32],["Q",54,120,54,87],["L",54,600],["Q",70,660.5,54,633],["Q",113.5,704,86,688],["Q",174,720,141,720],["L",654,720],["Q",714.5,704,687,720],["Q",758,660.5,742,688],["Q",774,600,774,633],["L",774,120],["Q",758,59.5,774,87],["Q",714.5,16,742,32],["Q",654,0,687,0],["Z"],["M",174,81],["L",654,81],["Q",681.5,92.5,670,81],["Q",693,120,693,104],["L",693,600],["Q",681.5,627.5,693,616],["Q",654,639,670,639],["L",174,639],["Q",146.5,627.5,158,639],["Q",135,600,135,616],["L",135,120],["Q",146.5,92.5,135,104],["Q",174,81,158,81],["Z"]]],"P":[791,[["M",56,0],["L",56,719],["L",656,719],["Q",716.5,702.5,689,719],["Q",760,659,744,686],["Q",776,599,776,632],["L",776,388],["Q",760,328,776,355],["Q",716.5,284.5,744,301],["Q",656,268,689,268],["L",137,268],["L",137,0],["Z"],["M",176,350],["L",656,350],["Q",683.5,361,672,350],["Q",695,388,695,372],["L",695,599],["Q",683.5,626.5,695,615],["Q",656,638,672,638],["L",176,638],["Q",148.5,626.5,160,638],["Q",137,599,137,615],["L",137,388],["Q",148.5,361,137,372],["Q",176,350,160,350],["Z"]]],"Q":[884,[["M",646,0],["L",646,36],["L",774,123],["L",774,81],["L",868,81],["L",868,0],["Z"],["M",174,0],["Q",113.5,16,141,0],["Q",70,59.5,86,32],["Q",54,120,54,87],["L",54,600],["Q",70,660.5,54,633],["Q",113.5,704,86,688],["Q",174,720,141,720],["L",654,720],["Q",714.5,704,687,720],["Q",758,660.5,742,688],["Q",774,600,774,633],["L",774,120],["Q",758,59.5,774,87],["Q",714.5,16,742,32],["Q",654,0,687,0],["Z"],["M",174,81],["L",654,81],["Q",681.5,92.5,670,81],["Q",693,120,693,104],["L",693,600],["Q",681.5,627.5,693,616],["Q",654,639,670,639],["L",174,639],["Q",146.5,627.5,158,639],["Q",135,600,135,616],["L",135,120],["Q",146.5,92.5,135,104],["Q",174,81,158,81],["Z"]]],"R":[825,[["M",664,0],["L",429,280],["L",535,280],["L",771,1],["L",771,0],["Z"],["M",56,0],["L",56,719],["L",656,719],["Q",716.5,702.5,689,719],["Q",760,659,744,686],["Q",776,599,776,632],["L",776,388],["Q",760,328,776,355],["Q",716.5,284.5,744,301],["Q",656,268,689,268],["L",137,268],["L",137,0],["Z"],["M",176,350],["L",656,350],["Q",683.5,361,672,350],["Q",695,388,695,372],["L",695,599],["Q",683.5,626.5,695,615],["Q",656,638,672,638],["L",176,638],["Q",148.5,626.5,160,638],["Q",137,599,137,615],["L",137,388],["Q",148.5,361,137,372],["Q",176,350,160,350],["Z"]]],"S":[822,[["M",171,0],["Q",110.5,16,138,0],["Q",67,59.5,83,32],["Q",51,120,51,87],["L",51,148],["L",132,148],["L",132,120],["Q",143.5,92.5,132,104],["Q",171,81,155,81],["L",651,81],["Q",678.5,92.5,667,81],["Q",690,120,690,104],["L",690,281],["Q",678.5,308,690,297],["Q",651,319,667,319],["L",171,319],["Q",110.5,335.5,138,319],["Q",67,379,83,352],["Q",51,439,51,406],["L",51,600],["Q",67,660.5,51,633],["Q",110.5,704,83,688],["Q",171,720,138,720],["L",651,720],["Q",711.5,704,684,720],["Q",755,660.5,739,688],["Q",771,600,771,633],["L",771,572],["L",690,572],["L",690,600],["Q",678.5,627.5,690,616],["Q",651,639,667,639],["L",171,639],["Q",143.5,627.5,155,639],["Q",132,600,132,616],["L",132,439],["Q",143.5,412,132,423],["Q",171,401,155,401],["L",651,401],["Q",711.5,384.5,684,401],["Q",755,341,739,368],["Q",771,281,771,314],["L",771,120],["Q",755,59.5,771,87],["Q",711.5,16,739,32],["Q",651,0,684,0],["Z"]]],"T":[759,[["M",340,0],["L",340,0],["L",340,639],["L",20,639],["L",20,720],["L",740,720],["L",740,639],["L",421,639],["L",421,0],["Z"]]],"U":[828,[["M",174,0],["Q",113.5,16,141,0],["Q",70,59.5,86,32],["Q",54,120,54,87],["L",54,720],["L",135,720],["L",135,120],["Q",146.5,92.5,135,104],["Q",174,81,158,81],["L",654,81],["Q",681.5,92.5,670,81],["Q",693,120,693,104],["L",693,720],["L",774,720],["L",774,120],["Q",758,59.5,774,87],["Q",714.5,16,742,32],["Q",654,0,687,0],["L",174,0],["Z"]]],"V":[1003,[["M",452,0],["L",452,0],["L",35,720],["L",130,720],["L",499,79],["L",867,720],["L",962,720],["L",546,0],["Z"]]],"W":[1179,[["M",297,0],["L",297,0],["L",35,720],["L",121,720],["L",332,142],["L",542,720],["L",640,720],["L",851,142],["L",1060,720],["L",1148,720],["L",886,0],["L",815,0],["L",591,615],["L",367,0],["Z"]]],"X":[812,[["M",46,0],["L",46,0],["L",46,1],["L",348,360],["L",46,719],["L",46,720],["L",150,720],["L",401,423],["L",651,720],["L",755,720],["L",755,719],["L",453,360],["L",756,1],["L",756,0],["L",651,0],["L",401,297],["L",150,0],["Z"]]],"Y":[806,[["M",363,0],["L",363,0],["L",363,271],["L",32,720],["L",125,720],["L",404,368],["L",680,720],["L",775,720],["L",444,271],["L",444,0],["Z"]]],"Z":[821,[["M",51,0],["L",51,0],["L",51,111],["L",679,639],["L",51,639],["L",51,720],["L",771,720],["L",771,609],["L",143,81],["L",771,81],["L",771,0],["Z"]]],"a":[694,[["M",173,0],["Q",112.5,16.5,140,0],["Q",68.5,60.5,85,33],["Q",52,121,52,88],["L",52,331],["L",560,331],["L",560,459],["Q",548.5,486.5,560,475],["Q",521,498,537,498],["L",52,498],["L",52,580],["L",521,580],["Q",582.5,563.5,555,580],["Q",626.5,519.5,610,547],["Q",643,459,643,492],["L",643,0],["Z"],["M",173,82],["L",560,82],["L",560,249],["L",134,249],["L",134,121],["Q",145.5,93.5,134,105],["Q",173,82,157,82],["Z"]]],"b":[667,[["M",54,0],["L",54,0],["L",54,770],["L",136,770],["L",136,580],["L",524,580],["Q",584.5,563.5,557,580],["Q",628.5,519.5,612,547],["Q",645,459,645,492],["L",645,121],["Q",628.5,60.5,645,88],["Q",584.5,16.5,612,33],["Q",524,0,557,0],["Z"],["M",176,82],["L",524,82],["Q",551.5,93.5,540,82],["Q",563,121,563,105],["L",563,459],["Q",551.5,486.5,563,475],["Q",524,498,540,498],["L",176,498],["Q",148,486.5,160,498],["Q",136,459,136,475],["L",136,121],["Q",148,93.5,136,105],["Q",176,82,160,82],["Z"]]],"c":[695,[["M",172,0],["Q",111.5,16.5,139,0],["Q",67.5,60.5,84,33],["Q",51,121,51,88],["L",51,459],["Q",67.5,519.5,51,492],["Q",111.5,563.5,84,547],["Q",172,580,139,580],["L",640,580],["L",640,498],["L",172,498],["Q",144.5,486.5,156,498],["Q",133,459,133,475],["L",133,121],["Q",144.5,93.5,133,105],["Q",172,82,156,82],["L",642,82],["L",642,0],["L",172,0],["Z"]]],"d":[667,[["M",145,0],["Q",83.5,16.5,111,0],["Q",39.5,60.5,56,33],["Q",23,121,23,88],["L",23,459],["Q",39.5,519.5,23,492],["Q",83.5,563.5,56,547],["Q",145,580,111,580],["L",532,580],["L",532,770],["L",614,770],["L",614,0],["L",145,0],["Z"],["M",145,82],["L",493,82],["Q",520.5,93.5,509,82],["Q",532,121,532,105],["L",532,459],["Q",520.5,486.5,532,475],["Q",493,498,509,498],["L",145,498],["Q",117.5,486.5,129,498],["Q",106,459,106,475],["L",106,121],["Q",117.5,93.5,106,105],["Q",145,82,129,82],["Z"]]],"e":[692,[["M",172,0],["Q",111.5,16.5,139,0],["Q",67.5,60.5,84,33],["Q",51,121,51,88],["L",51,459],["Q",67.5,519.5,51,492],["Q",111.5,563.5,84,547],["Q",172,580,139,580],["L",520,580],["Q",581.5,563.5,554,580],["Q",625.5,519.5,609,547],["Q",642,459,642,492],["L",642,249],["L",133,249],["L",133,121],["Q",144.5,93.5,133,105],["Q",172,82,156,82],["L",642,82],["L",642,0],["L",172,0],["Z"],["M",133,331],["L",559,331],["L",559,459],["Q",547.5,486.5,559,475],["Q",520,498,536,498],["L",172,498],["Q",144.5,486.5,156,498],["Q",133,459,133,475],["Z"]]],"f":[407,[["M",53,0],["L",53,0],["L",53,649],["Q",69,710.5,53,683],["Q",112.5,754,85,738],["Q",174,770,140,770],["L",386,770],["L",386,688],["L",174,688],["Q",146.5,676.5,158,688],["Q",135,649,135,665],["L",135,580],["L",386,580],["L",386,498],["L",135,498],["L",135,0],["Z"]]],"g":[683,[["M",148,-229],["L",148,-229],["L",148,-146],["L",510,-146],["Q",537.5,-134.5,526,-146],["Q",549,-107,549,-123],["L",549,0],["L",162,0],["Q",101.5,16.5,129,0],["Q",57.5,60.5,74,33],["Q",41,121,41,88],["L",41,459],["Q",57.5,519.5,41,492],["Q",101.5,563.5,74,547],["Q",162,580,129,580],["L",510,580],["Q",571.5,563.5,544,580],["Q",615,519.5,599,547],["Q",631,459,631,492],["L",631,-107],["Q",615,-168.5,631,-141],["Q",571.5,-212.5,599,-196],["Q",510,-229,544,-229],["Z"],["M",162,82],["L",510,82],["Q",537.5,93.5,526,82],["Q",549,121,549,105],["L",549,459],["Q",537.5,486.5,549,475],["Q",510,498,526,498],["L",162,498],["Q",134.5,486.5,146,498],["Q",123,459,123,475],["L",123,121],["Q",134.5,93.5,123,105],["Q",162,82,146,82],["Z"]]],"h":[668,[["M",54,0],["L",54,0],["L",54,770],["L",136,770],["L",136,580],["L",524,580],["Q",584.5,563.5,557,580],["Q",628.5,519.5,612,547],["Q",645,459,645,492],["L",645,0],["L",563,0],["L",563,459],["Q",551.5,486.5,563,475],["Q",524,498,540,498],["L",176,498],["Q",148,486.5,160,498],["Q",136,459,136,475],["L",136,0],["Z"]]],"i":[208,[["M",52,0],["L",52,0],["L",52,580],["L",134,580],["L",134,0],["Z"],["M",52,688],["L",52,688],["L",52,770],["L",134,770],["L",134,688],["Z"]]],"j":[239,[["M",-187,-243],["L",-187,-243],["L",-187,-160],["L",58,-160],["Q",85.5,-148.5,74,-160],["Q",97,-121,97,-137],["L",97,580],["L",180,580],["L",180,-121],["Q",163.5,-182.5,180,-155],["Q",119.5,-226.5,147,-210],["Q",58,-243,92,-243],["Z"],["M",97,688],["L",97,688],["L",97,770],["L",180,770],["L",180,688],["Z"]]],"k":[646,[["M",54,0],["L",54,0],["L",54,770],["L",136,770],["L",136,331],["L",296,331],["L",524,580],["L",632,580],["L",632,579],["L",369,290],["L",631,1],["L",631,0],["L",524,0],["L",296,249],["L",136,249],["L",136,0],["Z"]]],"l":[302,[["M",173,0],["Q",112.5,16.5,140,0],["Q",68.5,60.5,85,33],["Q",52,121,52,88],["L",52,770],["L",134,770],["L",134,121],["Q",145.5,93.5,134,105],["Q",173,82,157,82],["L",271,82],["L",271,0],["L",173,0],["Z"]]],"m":[978,[["M",54,0],["L",54,0],["L",54,580],["L",820,580],["Q",881.5,563.5,854,580],["Q",925,519.5,909,547],["Q",941,459,941,492],["L",941,0],["L",860,0],["L",860,459],["Q",848,486.5,860,475],["Q",820,498,836,498],["L",579,498],["Q",551.5,486.5,563,498],["Q",540,459,540,475],["L",540,0],["L",457,0],["L",457,459],["Q",445.5,486.5,457,475],["Q",418,498,434,498],["L",176,498],["Q",148.5,486.5,160,498],["Q",137,459,137,475],["L",137,0],["Z"]]],"n":[696,[["M",54,0],["L",54,0],["L",54,580],["L",524,580],["Q",584.5,563.5,557,580],["Q",628.5,519.5,612,547],["Q",645,459,645,492],["L",645,0],["L",563,0],["L",563,459],["Q",551.5,486.5,563,475],["Q",524,498,540,498],["L",176,498],["Q",148,486.5,160,498],["Q",136,459,136,475],["L",136,0],["Z"]]],"o":[692,[["M",172,0],["Q",111.5,16.5,139,0],["Q",67.5,60.5,84,33],["Q",51,121,51,88],["L",51,459],["Q",67.5,519.5,51,492],["Q",111.5,563.5,84,547],["Q",172,580,139,580],["L",520,580],["Q",581.5,563.5,554,580],["Q",625.5,519.5,609,547],["Q",642,459,642,492],["L",642,121],["Q",625.5,60.5,642,88],["Q",581.5,16.5,609,33],["Q",520,0,554,0],["L",172,0],["Z"],["M",172,82],["L",520,82],["Q",547.5,93.5,536,82],["Q",559,121,559,105],["L",559,459],["Q",547.5,486.5,559,475],["Q",520,498,536,498],["L",172,498],["Q",144.5,486.5,156,498],["Q",133,459,133,475],["L",133,121],["Q",144.5,93.5,133,105],["Q",172,82,156,82],["Z"]]],"p":[664,[["M",54,-230],["L",54,-230],["L",54,580],["L",524,580],["Q",584.5,563.5,557,580],["Q",628.5,519.5,612,547],["Q",645,459,645,492],["L",645,121],["Q",628.5,60.5,645,88],["Q",584.5,16.5,612,33],["Q",524,0,557,0],["L",136,0],["L",136,-230],["Z"],["M",176,82],["L",524,82],["Q",551.5,93.5,540,82],["Q",563,121,563,105],["L",563,459],["Q",551.5,486.5,563,475],["Q",524,498,540,498],["L",176,498],["Q",148,486.5,160,498],["Q",136,459,136,475],["L",136,121],["Q",148,93.5,136,105],["Q",176,82,160,82],["Z"]]],"q":[664,[["M",529,-230],["L",529,-230],["L",529,0],["L",142,0],["Q",80.5,16.5,108,0],["Q",36.5,60.5,53,33],["Q",20,121,20,88],["L",20,459],["Q",36.5,519.5,20,492],["Q",80.5,563.5,53,547],["Q",142,580,108,580],["L",611,580],["L",611,-230],["Z"],["M",142,82],["L",490,82],["Q",517.5,93.5,506,82],["Q",529,121,529,105],["L",529,459],["Q",517.5,486.5,529,475],["Q",490,498,506,498],["L",142,498],["Q",114.5,486.5,126,498],["Q",103,459,103,475],["L",103,121],["Q",114.5,93.5,103,105],["Q",142,82,126,82],["Z"]]],"r":[512,[["M",52,0],["L",52,0],["L",52,459],["Q",68.5,519.5,52,492],["Q",112.5,563.5,85,547],["Q",173,580,140,580],["L",499,580],["L",499,498],["L",173,498],["Q",145.5,486.5,157,498],["Q",134,459,134,475],["L",134,0],["Z"]]],"s":[686,[["M",169,0],["Q",108.5,16.5,136,0],["Q",64.5,60.5,81,33],["Q",48,121,48,88],["L",48,129],["L",130,129],["L",130,121],["Q",141.5,93.5,130,105],["Q",169,82,153,82],["L",517,82],["Q",544.5,93.5,533,82],["Q",556,121,556,105],["L",556,210],["Q",544.5,237.5,556,226],["Q",517,249,533,249],["L",169,249],["Q",108.5,265.5,136,249],["Q",64.5,309.5,81,282],["Q",48,370,48,337],["L",48,459],["Q",64.5,519.5,48,492],["Q",108.5,563.5,81,547],["Q",169,580,136,580],["L",517,580],["Q",578.5,563.5,551,580],["Q",622.5,519.5,606,547],["Q",639,459,639,492],["L",639,451],["L",556,451],["L",556,459],["Q",544.5,486.5,556,475],["Q",517,498,533,498],["L",169,498],["Q",141.5,486.5,153,498],["Q",130,459,130,475],["L",130,370],["Q",141.5,342.5,130,354],["Q",169,331,153,331],["L",517,331],["Q",578.5,314.5,551,331],["Q",622.5,270.5,606,298],["Q",639,210,639,243],["L",639,121],["Q",622.5,60.5,639,88],["Q",578.5,16.5,606,33],["Q",517,0,551,0],["L",169,0],["Z"]]],"t":[410,[["M",174,0],["Q",112.5,16.5,140,0],["Q",69,60.5,85,33],["Q",53,121,53,88],["L",53,770],["L",135,770],["L",135,580],["L",386,580],["L",386,498],["L",135,498],["L",135,121],["Q",146.5,93.5,135,105],["Q",174,82,158,82],["L",386,82],["L",386,0],["L",174,0],["Z"]]],"u":[695,[["M",174,0],["Q",113.5,16.5,141,0],["Q",69.5,60.5,86,33],["Q",53,121,53,88],["L",53,580],["L",135,580],["L",135,121],["Q",146.5,93.5,135,105],["Q",174,82,158,82],["L",522,82],["Q",550,93.5,538,82],["Q",562,121,562,105],["L",562,580],["L",644,580],["L",644,121],["Q",627.5,60.5,644,88],["Q",583.5,16.5,611,33],["Q",522,0,556,0],["L",174,0],["Z"]]],"v":[790,[["M",341,0],["L",341,0],["L",21,580],["L",117,580],["L",389,80],["L",661,580],["L",757,580],["L",436,0],["Z"]]],"w":[1071,[["M",263,0],["L",263,0],["L",35,580],["L",123,580],["L",299,148],["L",486,580],["L",594,580],["L",793,149],["L",957,580],["L",1046,580],["L",827,0],["L",756,0],["L",540,479],["L",335,0],["Z"]]],"x":[692,[["M",46,0],["L",46,0],["L",46,1],["L",288,295],["L",46,579],["L",46,580],["L",154,580],["L",342,360],["L",531,580],["L",638,580],["L",638,579],["L",396,295],["L",639,1],["L",639,0],["L",531,0],["L",342,232],["L",154,0],["Z"]]],"y":[685,[["M",149,-230],["L",149,-230],["L",149,-147],["L",511,-147],["Q",538.5,-135.5,527,-147],["Q",550,-108,550,-124],["L",550,0],["L",163,0],["Q",102.5,16.5,130,0],["Q",58.5,60.5,75,33],["Q",42,121,42,88],["L",42,578],["L",124,578],["L",124,121],["Q",135.5,93.5,124,105],["Q",163,82,147,82],["L",511,82],["Q",538.5,93.5,527,82],["Q",550,121,550,105],["L",550,578],["L",632,578],["L",632,-108],["Q",616,-169.5,632,-142],["Q",572.5,-213.5,600,-197],["Q",511,-230,545,-230],["Z"]]],"z":[698,[["M",54,0],["L",54,0],["L",54,112],["L",555,498],["L",54,498],["L",54,580],["L",645,580],["L",645,468],["L",144,82],["L",645,82],["L",645,0],["Z"]]],".":[214,[["M",54,0],["L",54,0],["L",54,82],["L",136,82],["L",136,0],["Z"]]],"_":[828,[["M",54,-82],["L",54,-82],["L",54,0],["L",782,0],["L",782,-82],["Z"]]],"-":[517,[["M",59,255],["L",59,255],["L",59,337],["L",449,337],["L",449,255],["Z"]]]};
function wordmark(parent,value,size,tone,maxWidth) {
  const name=String(value);
  // Fall back to the full native label rather than clipping long names.
  if(!name.length||!Array.from(name).every(c=>own(WORDMARK_GLYPHS,c))||
      name.length>22||name.split("").reduce((n,c)=>n+WORDMARK_GLYPHS[c][0],0)*size/WORDMARK_UNITS>maxWidth) {
    return txt(parent,name,size,tone,true);
  }
  try {
    const scale=size/WORDMARK_UNITS, width=Math.ceil(name.split("").reduce((n,c)=>n+WORDMARK_GLYPHS[c][0],0)*scale)+2;
    const height=Math.ceil(size*1.35);
    const d=new DrawContext();d.size=new Size(width,height);d.opaque=false;d.respectScreenScale=true;
    d.setFillColor(color(tone));
    let offset=1;
    const baseline=size*0.98;
    for(const c of name){
      const [advance,commands]=WORDMARK_GLYPHS[c],p=new Path();
      const point=(x,y)=>new Point(offset+x*scale,baseline-y*scale);
      for(const [op,x,y,cx,cy] of commands){
        if(op==="M")p.move(point(x,y));
        else if(op==="L")p.addLine(point(x,y));
        else if(op==="Q")p.addQuadCurve(point(x,y),point(cx,cy));
        else if(op==="Z")p.closeSubpath();
      }
      d.addPath(p);d.fillPath();offset+=advance*scale;
    }
    const image=parent.addImage(d.getImage());image.imageSize=new Size(width,height);
    return image;
  }catch{return txt(parent,name,size,tone,true);}
}

function stack(parent,horizontal=false) {
  const s=parent.addStack();horizontal?s.layoutHorizontally():s.layoutVertically();
  if(horizontal)s.centerAlignContent();s.spacing=0;return s;
}
function line(parent,left,right,tone=C.muted,size=11) {
  const r=stack(parent,true);txt(r,left,size,C.muted);r.addSpacer();txt(r,right,size,tone,true);return r;
}
function badge(parent,state,l) {
  const s=stateInfo(state,l);txt(parent,"● "+s.label,10,s.color,true);
}
function graph(parent,values,tone,w,h,l) {
  const groups=graphPoints(values,w,h);
  if(!groups.length){
    // Reserve the same chart footprint as a populated graph. Missing data
    // must not move either metric column or be represented as a zero line.
    const empty=stack(parent);empty.size=new Size(w,h);
    const label=stack(empty,true);txt(label,tr("No history",l),10,C.muted);label.addSpacer();
    empty.addSpacer();return;
  }
  const d=new DrawContext();d.size=new Size(w,h);d.opaque=false;d.respectScreenScale=true;
  d.setStrokeColor(color(C.line));d.setLineWidth(0.6);
  for(const y of [2,h/2,h-2]){
    const p=new Path();p.move(new Point(0,y));p.addLine(new Point(w,y));d.addPath(p);d.strokePath();
  }
  d.setStrokeColor(color(tone));d.setFillColor(color(tone));d.setLineWidth(1.7);
  for(const group of groups){
    if(group.length===1){d.fillEllipse(new Rect(group[0][0]-1.5,group[0][1]-1.5,3,3));continue;}
    const p=new Path();p.move(new Point(...group[0]));
    for(const xy of group.slice(1))p.addLine(new Point(...xy));
    d.addPath(p);d.strokePath();
  }
  const image=parent.addImage(d.getImage());image.imageSize=new Size(w,h);
}
function bar(parent,value,tone,width=60) {
  const d=new DrawContext();d.size=new Size(width,4);d.opaque=false;d.respectScreenScale=true;
  d.setFillColor(color(C.line));d.fillRect(new Rect(0,0,width,4));
  if(pct(value)){d.setFillColor(color(tone));d.fillRect(new Rect(0,0,width*value/100,4));}
  const i=parent.addImage(d.getImage());i.imageSize=new Size(width,4);
}
function countBlock(parent,label,entries,l,stale) {
  const c=counts(entries),s=stack(parent);
  txt(s,tr(label,l),9,C.muted,true);
  txt(s,c.total?c.ok+"/"+c.total:"—",15,stale?C.muted:c.bad?C.bad:c.unknown?C.warn:c.total?C.good:C.muted,true);
  return s;
}
function hostHead(parent,host,tone,l) {
  const r=stack(parent,true);wordmark(r,host.name,20,tone,150);r.addSpacer();badge(r,health(host),l);
  parent.addSpacer(3);txt(parent,tr("Last snapshot",l)+" · "+duration(host.age),10,C.muted);
}
function serviceList(parent,host,l,max=8) {
  const entries=[...host.data.containers,...host.data.targets.map(([k,v])=>[k+" (check)",v])];
  if(!entries.length)return;
  parent.addSpacer(7);
  const c=counts(entries);line(parent,tr("SERVICES",l),c.ok+"/"+c.total,
    host.state!=="fresh"?C.muted:c.bad?C.bad:c.unknown?C.warn:C.good,10);
  const sorted=entries.slice().sort((a,b)=>(a[1]===false?0:a[1]===null?1:2)-(b[1]===false?0:b[1]===null?1:2));
  for(let i=0;i<Math.min(sorted.length,max);i+=2){
    const row=stack(parent,true);
    for(const [name,value] of sorted.slice(i,i+2)){
      const cell=stack(row,true);
      // Fixed conservative column widths for a large phone widget.
      cell.size=new Size(130,15);
      txt(cell,"●",10,host.state!=="fresh"?C.muted:value===true?C.good:value===false?C.bad:C.unknown);
      cell.addSpacer(4);txt(cell,name,10,host.state!=="fresh"?C.muted:C.text);
      cell.addSpacer();
      if(i+1<Math.min(sorted.length,max))row.addSpacer(6);
    }
    row.addSpacer();
  }
  if(sorted.length>max)txt(parent,"+"+(sorted.length-max)+" "+tr("more",l),10,C.muted);
}
function recoveryLine(parent,host,l) {
  const r=host.data?.recovery;if(!r)return;
  const fields=["storage_status","backup_status","timer_status","monitor_status","freshness_status","integrity_status"];
  const bad=fields.some(k=>["error","warning","budget-exceeded"].includes(r[k]));
  const known=fields.every(k=>r[k]==="ok"||r[k]==="running");
  parent.addSpacer(5);
  line(parent,tr("RECOVERY",l),tr(bad?"DEGRADED":known?"HEALTHY":"UNKNOWN",l),
    host.state!=="fresh"?C.muted:bad?C.warn:known?C.good:C.unknown);
}
function single(parent,host,family,tone,l) {
  hostHead(parent,host,tone,l);
  if(!host.data){parent.addSpacer(8);txt(parent,tr("No snapshot",l),12,C.muted);return;}
  const d=host.data,m=d.metrics,stale=host.state!=="fresh";
  const v=stale?C.muted:C.text;
  parent.addSpacer(7);
  if(family==="small"){
    for(const [label,value] of [["CPU",m.cpu_pct],["RAM",m.ram_pct],["SSD",m.disk_pct]])
      line(parent,label,formatPct(value),v,11);
    return;
  }
  const row=stack(parent,true);
  for(const [name,value,series,c] of [["CPU",m.cpu_pct,d.cpu,C.cpu],["RAM",m.ram_pct,d.ram,C.ram]]){
    const cell=stack(row);
    txt(cell,name+" · 24H",10,C.muted,true);
    txt(cell,formatPct(value),22,v,true);
    cell.addSpacer(3);graph(cell,series,stale?C.muted:c,126,family==="large"?34:24,l);
    row.addSpacer();
  }
  if(family!=="large")return;
  parent.addSpacer(8);
  const summary=stack(parent,true),disk=stack(summary);
  txt(disk,"SSD",9,C.muted,true);txt(disk,formatPct(m.disk_pct),17,v,true);
  disk.addSpacer(3);bar(disk,m.disk_pct,stale?C.muted:C.cpu,66);
  txt(disk,gib(m.disk_free_bytes)+" "+tr("free",l),9,C.muted);
  summary.addSpacer();countBlock(summary,"CONTAINERS",d.containers,l,stale);
  summary.addSpacer();countBlock(summary,"TARGETS",d.targets,l,stale);
  serviceList(parent,host,l,8);recoveryLine(parent,host,l);
}
function compactCard(parent,host,tone,l) {
  const p=stack(parent);p.backgroundColor=color(C.panel);p.cornerRadius=9;p.setPadding(7,8,7,8);
  const head=stack(p,true);wordmark(head,host.name,18,tone,104);head.addSpacer();
  txt(head,"●",11,stateInfo(health(host),l).color);
  p.addSpacer(3);
  if(!host.data){txt(p,tr("No snapshot",l),10,C.muted);return;}
  const m=host.data.metrics,stale=host.state!=="fresh";
  for(const [label,value] of [["CPU",m.cpu_pct],["RAM",m.ram_pct],["SSD",m.disk_pct]]){
    const r=stack(p,true);txt(r,label,10,C.muted);r.addSpacer(4);
    bar(r,value,stale?C.muted:tone,38);r.addSpacer();txt(r,formatPct(value),11,stale?C.muted:C.text,true);
  }
  p.addSpacer(4);graph(p,host.data.cpu,stale?C.muted:tone,112,25,l);
  line(p,"↑ "+duration(m.uptime_seconds),duration(host.age),C.muted,9);
}
function clockTime(at) {
  const d=new Date(at*1000),pad=n=>String(n).padStart(2,"0");
  return [d.getHours(),d.getMinutes(),d.getSeconds()].map(pad).join(":");
}
function render(view,family,prefs,selector="",demo=false) {
  const w=new ListWidget();w.backgroundColor=color(C.bg);w.setPadding(12,13,11,13);w.spacing=0;
  w.refreshAfterDate=new Date(Date.now()+300000);
  const lang=prefs.lang||"en";
  const hosts=selector?view.hosts.filter(h=>h.name===selector):view.hosts;
  const head=stack(w,true);txt(head,"HOMELAB SENTINEL",family==="small"?10:12,C.text,true);
  head.addSpacer();if(demo)txt(head,"DEMO",9,C.warn,true);
  w.addSpacer(7);
  if(!hosts.length){txt(w,tr("No snapshot",lang),12,C.muted);w.addSpacer();line(w,tr("Read only",lang),clockTime(view.at),C.muted,9);return w;}
  const multi=hosts.length>1&&family!=="small";
  if(!multi){
    single(w,hosts[0],family,prefs.color,lang);
    if(hosts.length>1)txt(w,"+"+(hosts.length-1)+" "+tr("more",lang),9,C.muted);
  } else {
    const row=stack(w,true);
    compactCard(row,hosts[0],prefs.color,lang);row.addSpacer(7);
    compactCard(row,hosts[1],PALETTE[1],lang);
    if(hosts.length>2){w.addSpacer(5);txt(w,"+"+(hosts.length-2)+" "+tr("more",lang),10,C.muted);}
    if(family==="large"){
      if(view.dns){w.addSpacer(7);const dns=view.dns;
        line(w,"DNS",tr(dns.state==="healthy"?"HEALTHY":dns.state==="degraded"?"DEGRADED":"UNKNOWN",lang),
          dns.state==="healthy"?C.good:dns.state==="degraded"?C.warn:C.unknown);
        if(dns.owner)txt(w,"VIP · "+dns.owner,10,C.muted);}
      for(const h of hosts.slice(0,2))if(h.data){
        w.addSpacer(5);const c=counts(h.data.containers);
        line(w,h.name+" · "+tr("CONTAINERS",lang),c.total?c.ok+"/"+c.total:"—",
          h.state!=="fresh"?C.muted:c.bad?C.bad:c.unknown?C.warn:c.total?C.good:C.muted);
        recoveryLine(w,h,lang);
      }
    }
  }
  w.addSpacer();
  const footer=stack(w,true);
  if(!multi&&hosts[0].data&&family==="large"){
    txt(footer,"↑ "+duration(hosts[0].data.metrics.uptime_seconds),9,C.muted);footer.addSpacer();
    txt(footer,tr("Read only",lang),9,C.muted);
  }else txt(footer,tr("Read only",lang)+(family==="small"?"":" · "+VERSION),9,C.muted);
  footer.addSpacer();txt(footer,clockTime(view.at),9,C.muted);
  return w;
}
function errorWidget(message,l="en") {
  const w=new ListWidget();w.backgroundColor=color(C.bg);w.setPadding(12,12,12,12);
  txt(w,"HOMELAB SENTINEL",11,C.text,true);w.addSpacer(8);
  badge(w,"offline",l);w.addSpacer(5);txt(w,tr(message,l),11,C.muted);
  w.refreshAfterDate=new Date(Date.now()+300000);return w;
}
function loadPrefs(){
  return Keychain.contains(KEY)?settings(JSON.parse(Keychain.get(KEY))):null;
}
async function fetchModel(prefs){
  const r=new Request(prefs.origin+"/v1/status");
  r.method="GET";r.timeoutInterval=10;r.allowInsecureRequest=false;r.onRedirect=()=>null;
  r.headers={Authorization:"Bearer "+prefs.token,"Accept":"application/json",
    "User-Agent":"Homelab-Sentinel-Scriptable/dev6","Cache-Control":"no-cache"};
  const raw=await r.loadString();
  if(r.response?.statusCode!==200||typeof raw!=="string"||raw.length>2300000)
    throw Error("API unavailable");
  return model(JSON.parse(raw));
}
async function setup(){
  const a=new Alert();a.title="Homelab Sentinel OSS";
  a.message="Enter your own HTTPS Worker origin and its dedicated READ_TOKEN. No write token. The settings stay in Scriptable Keychain.";
  a.addTextField("https://your-worker.example.com","");
  a.addSecureTextField("Read token (64 hex characters)","");
  a.addTextField("Host color (#RRGGBB)","#00FFFF");
  a.addTextField("Language (en/de)","en");a.addAction("Verify and save");a.addCancelAction("Cancel");
  if(await a.presentAlert()!==0)return;
  try{
    const p=settings({origin:a.textFieldValue(0),token:a.textFieldValue(1).trim(),
      color:a.textFieldValue(2).trim(),lang:a.textFieldValue(3).trim().toLowerCase()});
    await fetchModel(p);Keychain.set(KEY,JSON.stringify(p));
    const ok=new Alert();ok.title="Connected";ok.message="Read-only API verified. Settings saved.";ok.addAction("OK");await ok.presentAlert();
  }catch{
    const fail=new Alert();fail.title="Setup failed";fail.message="Check HTTPS origin, read token and API availability. Previous settings were not changed.";fail.addAction("OK");await fail.presentAlert();
  }
}
function demoModel(multi=false){
  const now=Math.floor(Date.now()/1000),end=Math.floor(now/1800)*1800;
  const series=(base,amp)=>Array.from({length:49},(_,i)=>[end-(48-i)*1800,
    i===21?null:Math.round((base+amp*Math.sin(i*1.3)+amp/2*Math.sin(i*0.4))*10)/10]);
  const mk=(name,cpu,ram,disk)=>({state:"fresh",received_at:now-24,age_seconds:24,data:{
    schema_version:1,host:name,generated_at:now-24,metrics:{cpu_pct:cpu,ram_pct:ram,disk_pct:disk,
    ram_total_bytes:17179869184,disk_free_bytes:344671125504,uptime_seconds:155000},
    history:{cpu:series(cpu,3),ram:series(ram,2)},containers:{web:true,dns:true,media:true,backup:true},
    targets:{http:true,dns:true},infrastructure:{}}});
  return model({schema_version:1,generated_at:now,hosts:multi?{"node-a":mk("node-a",12,33,29),
    "node-b":mk("node-b",5,16,13)}:{"node-a":mk("node-a",12,33,29)},
    dns:multi?{state:"healthy",owner:"node-a",reason:null}:null},now);
}
async function preview(w,family){
  if(family==="small")await w.presentSmall();
  else if(family==="medium")await w.presentMedium();else await w.presentLarge();
}
async function main(){
  if(config.runsInWidget){
    let w;let p;
    try{p=loadPrefs();w=p?render(await fetchModel(p),config.widgetFamily||"large",p,
      String(args.widgetParameter||"").trim()):errorWidget("Run setup in Scriptable");}
    catch{w=errorWidget("API unavailable",p?.lang);}
    Script.setWidget(w);Script.complete();return;
  }
  const menu=new Alert();menu.title="Homelab Sentinel OSS";
  menu.addAction("Configure connection");menu.addAction("Live preview");
  menu.addAction("Demo · Single host");menu.addAction("Demo · Multi host");
  menu.addDestructiveAction("Remove saved connection");menu.addCancelAction("Cancel");
  const choice=await menu.presentSheet();
  if(choice===0)await setup();
  if(choice===4){
    const confirm=new Alert();confirm.title="Remove OSS connection?";confirm.addDestructiveAction("Remove");confirm.addCancelAction("Cancel");
    if(await confirm.presentAlert()===0&&Keychain.contains(KEY))Keychain.remove(KEY);
  }
  if([1,2,3].includes(choice)){
    const size=new Alert();size.title="Widget size";size.addAction("Large");size.addAction("Medium");size.addAction("Small");size.addCancelAction("Cancel");
    const i=await size.presentSheet();if(i<0){Script.complete();return;}
    const family=["large","medium","small"][i];let p,w;
    try{
      p=choice===1?loadPrefs():{color:PALETTE[0],lang:"en"};
      w=p?render(choice===1?await fetchModel(p):demoModel(choice===3),family,p,"",choice!==1):
        errorWidget("Run setup in Scriptable");
    }catch{w=errorWidget("API unavailable",p?.lang);}
    await preview(w,family);
  }
  Script.complete();
}

await main();
