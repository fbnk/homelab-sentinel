// Variables used by Scriptable.
// These must be at the very top of the file. Do not edit.
// icon-color: cyan; icon-glyph: server;
// Homelab Sentinel OSS — Scriptable preview, API schema v1.
// Local OFL wordmark outlines; no dependencies, hard-coded deployment URLs or tokens.

/*
Application code only; the embedded wordmark outline data and scale
are separately licensed under SIL OFL 1.1 (see notice below).

MIT License

Copyright (c) 2026 fbnk

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/

const KEY = "homelab-sentinel-oss.widget.v1";
const VERSION = "0.1.0-alpha.3";
const C = {bg:"#101521",panel:"#181F2B",line:"#283343",text:"#EEF2F8",
  muted:"#98A5B9",good:"#78DB8A",bad:"#FF727D",warn:"#FFB000",unknown:"#8993A3",
  cpu:"#72A5FF",ram:"#AA91FF"};
const PALETTE = ["#00FFFF","#FFB000","#A78BFA","#74D99A"];
const HOST = /^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$/;
const HEX = /^#[a-fA-F0-9]{6}$/;
const TOKEN = /^[a-f0-9]{64}$/;
const MAX_HOST_COLORS = 32;
const MAX_HOST_COLOR_JSON = 8192;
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
function hostColorMap(value) {
  if(!obj(value)||Object.keys(value).length>MAX_HOST_COLORS)
    throw Error("Invalid host colors");
  const result=Object.create(null);
  for(const [name,tone] of Object.entries(value)){
    if(!HOST.test(name)||typeof tone!=="string"||!HEX.test(tone))
      throw Error("Invalid host colors");
    result[name]=tone;
  }
  return result;
}
function parseHostColors(raw) {
  if(typeof raw!=="string"||raw.length>MAX_HOST_COLOR_JSON)
    throw Error("Invalid host colors");
  return hostColorMap(raw.trim()?JSON.parse(raw):{});
}
function hostAccent(prefs,name,fallback) {
  const map=own(prefs,"hostColors")?prefs.hostColors:null;
  return obj(map)&&own(map,name)?map[name]:fallback;
}
function settings(value) {
  if (!obj(value) || !origin(value.origin) || typeof value.token!=="string" ||
      !TOKEN.test(value.token) || typeof value.color!=="string" || !HEX.test(value.color))
    throw Error("Invalid configuration");
  return {origin:origin(value.origin),token:value.token,color:value.color,
    lang:value.lang==="de"?"de":"en",
    hostColors:hostColorMap(own(value,"hostColors")?value.hostColors:{})};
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
         // Absence is neutral. A malformed present value remains observable as unknown.
         recovery:own(d,"recovery")?(obj(d.recovery)?d.recovery:{}):null}};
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
function recoveryState(r) {
  if(!obj(r))return "unknown";
  const fields=["storage_status","backup_status","timer_status","monitor_status",
    "freshness_status","integrity_status"];
  if(!fields.every(k=>own(r,k)&&typeof r[k]==="string"))return "unknown";
  const allowed={
    storage_status:["ok","warning","budget-exceeded","unknown"],
    backup_status:["ok","running","error","unknown"],
    timer_status:["ok","error","unknown"],
    monitor_status:["ok","error","unknown","disabled"],
    freshness_status:["ok","warning","unknown"],
    integrity_status:["ok","warning","unknown"]
  };
  if(!fields.every(k=>allowed[k].includes(r[k])))return "unknown";
  if(fields.some(k=>["error","warning","budget-exceeded"].includes(r[k])))return "bad";
  // A running backup is known in-progress, not an all-clear for alert resolution.
  const required=["storage_status","backup_status","timer_status","freshness_status","integrity_status"];
  const requiredKnown=required.every(k=>r[k]==="ok"||(k==="backup_status"&&r[k]==="running"));
  const monitorKnown=r.monitor_status==="ok"||r.monitor_status==="disabled";
  return requiredKnown&&monitorKnown?"good":"unknown";
}
function health(host) {
  if(host.state!=="fresh") return host.state;
  const all=counts([...host.data.containers,...host.data.targets]);
  // Recovery is optional: absence is neutral, but a present malformed object is not.
  const recovery=host.data.recovery===null?"good":recoveryState(host.data.recovery);
  return all.bad||recovery==="bad"?"degraded":
    all.unknown||recovery==="unknown"?"partial":"fresh";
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
// Local wordmark outlines derived from upstream Orbitron Bold (weight 700).
// Source: googlefonts/orbitron-vf, fonts/ttf/Orbitron-Bold.ttf.
// Original font blob: 8bb4383b73d0d105383ecd1f1a0b42617107c2e7; license blob: 91ede459e18c22d3f2ba7c27d925b49cc945abe4.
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
const WORDMARK_GLYPHS = {"0":[834,[["M",195,0],["Q",125.5,20.5,157,0],["Q",75.5,74,94,41],["Q",57,144,57,107],["L",57,579],["Q",75.5,649,57,617],["Q",125.5,700.5,94,681],["Q",195,720,157,720],["L",632,720],["Q",701.5,700.5,670,720],["Q",751.5,649,733,681],["Q",770,579,770,617],["L",770,144],["Q",751.5,74,770,107],["Q",701.5,20.5,733,41],["Q",632,0,670,0],["Z"],["M",188,574],["L",188,260],["L",579,586],["L",200,586],["Q",188,574,188,586],["Z"],["M",639,464],["L",248,138],["L",627,138],["Q",639,150,639,138],["Z"]]],"1":[391,[["M",363,0],["L",231,0],["L",231,531],["L",174,461],["L",1,461],["L",218,720],["L",363,720],["Z"]]],"2":[830,[["M",770,0],["L",57,0],["L",57,276],["Q",75.5,345.5,57,314],["Q",125.5,395.5,94,377],["Q",195,414,157,414],["L",627,414],["Q",639,426,639,414],["L",639,577],["Q",627,589,639,589],["L",200,589],["Q",188,577,188,589],["L",188,528],["L",57,528],["L",57,582],["Q",75.5,652,57,621],["Q",125.5,701.5,94,683],["Q",195,720,157,720],["L",632,720],["Q",701.5,701.5,670,720],["Q",751.5,652,733,683],["Q",770,582,770,621],["L",770,420],["Q",751.5,351,770,382],["Q",701.5,301,733,320],["Q",632,282,670,282],["L",200,282],["Q",188,270,188,282],["L",188,143],["Q",200,131,188,131],["L",770,131],["Z"]]],"3":[826,[["M",192,0],["Q",122,19,153,0],["Q",72,69,91,38],["Q",53,138,53,100],["L",53,181],["L",184,181],["L",184,143],["Q",196,131,184,131],["L",623,131],["Q",636,143,636,131],["L",636,287],["Q",623,299,636,299],["L",177,299],["L",177,430],["L",595,430],["Q",607,442,607,430],["L",607,577],["Q",595,589,607,589],["L",196,589],["Q",184,577,184,589],["L",184,530],["L",53,530],["L",53,582],["Q",72,652,53,621],["Q",122,701.5,91,683],["Q",192,720,153,720],["L",600,720],["Q",670,701.5,639,720],["Q",719.5,652,701,683],["Q",738,582,738,621],["L",738,436],["Q",730,388,738,411],["Q",757.5,343.5,748,369],["Q",767,292,767,318],["L",767,138],["Q",748,69,767,100],["Q",698,19,729,38],["Q",629,0,667,0],["Z"]]],"4":[730,[["M",590,0],["L",459,0],["L",459,181],["L",6,181],["L",6,304],["L",467,720],["L",590,720],["L",590,313],["L",691,313],["L",691,181],["L",590,181],["Z"],["M",459,521],["L",210,313],["L",459,313],["Z"]]],"5":[830,[["M",195,0],["Q",125.5,19,157,0],["Q",75.5,69,94,38],["Q",57,138,57,100],["L",57,185],["L",188,185],["L",188,143],["Q",200,131,188,131],["L",627,131],["Q",639,143,639,131],["L",639,289],["Q",627,301,639,301],["L",57,301],["L",57,720],["L",770,720],["L",770,589],["L",200,589],["Q",188,577,188,589],["L",188,445],["Q",200,433,188,433],["L",632,433],["Q",701.5,414.5,670,433],["Q",751.5,364.5,733,396],["Q",770,295,770,333],["L",770,138],["Q",751.5,69,770,100],["Q",701.5,19,733,38],["Q",632,0,670,0],["Z"]]],"6":[820,[["M",195,0],["Q",125.5,19,157,0],["Q",75.5,69,94,38],["Q",57,138,57,100],["L",57,582],["Q",75.5,652,57,621],["Q",125.5,701.5,94,683],["Q",195,720,157,720],["L",656,720],["L",656,589],["L",200,589],["Q",188,577,188,589],["L",188,446],["Q",200,434,188,434],["L",632,434],["Q",701.5,415.5,670,434],["Q",751.5,365.5,733,397],["Q",770,296,770,334],["L",770,138],["Q",751.5,69,770,100],["Q",701.5,19,733,38],["Q",632,0,670,0],["Z"],["M",200,131],["L",627,131],["Q",639,143,639,131],["L",639,290],["Q",627,302,639,302],["L",188,302],["L",188,143],["Q",200,131,188,131],["Z"]]],"7":[660,[["M",602,0],["L",471,0],["L",471,578],["Q",459,590,471,590],["L",3,590],["L",3,721],["L",464,721],["Q",533.5,702.5,502,721],["Q",583.5,652.5,565,684],["Q",602,583,602,621],["Z"]]],"8":[834,[["M",195,0],["Q",125.5,19,157,0],["Q",75.5,69,94,38],["Q",57,138,57,100],["L",57,295],["Q",63,331.5,57,313],["Q",78,367,69,350],["Q",63,402.5,69,384],["Q",57,440,57,421],["L",57,582],["Q",75.5,652,57,621],["Q",125.5,701.5,94,683],["Q",195,720,157,720],["L",632,720],["Q",721.5,687,682,720],["Q",770,607,761,654],["L",770,440],["Q",749,367,770,403],["Q",770,295,770,333],["L",770,138],["Q",751.5,69,770,100],["Q",701.5,19,733,38],["Q",632,0,670,0],["Z"],["M",188,434],["Q",200,422,188,422],["L",627,422],["Q",639,434,639,422],["L",639,576],["Q",627,588,639,588],["L",200,588],["Q",188,576,188,588],["Z"],["M",188,143],["Q",200,131,188,131],["L",627,131],["Q",639,143,639,131],["L",639,289],["Q",627,301,639,301],["L",200,301],["Q",188,289,188,301],["Z"]]],"9":[828,[["M",192,0],["Q",103,38,142,0],["Q",53,131,64,76],["L",624,131],["Q",636,143,636,131],["L",636,276],["Q",624,288,636,288],["L",192,288],["Q",122.5,307,154,288],["Q",72,357.5,91,326],["Q",53,427,53,389],["L",53,582],["Q",72,652,53,621],["Q",122.5,701.5,91,683],["Q",192,720,154,720],["L",629,720],["Q",698,701.5,667,720],["Q",748,652,729,683],["Q",767,582,767,621],["L",767,138],["Q",748,69,767,100],["Q",698,19,729,38],["Q",629,0,667,0],["Z"],["M",185,432],["Q",197,420,185,420],["L",636,420],["L",636,577],["Q",624,589,636,589],["L",197,589],["Q",185,577,185,589],["Z"]]],"A":[836,[["M",190,242],["L",190,0],["L",58,0],["L",58,581],["Q",77,650.5,58,619],["Q",127.5,701,96,682],["Q",197,720,159,720],["L",638,720],["Q",708,701,676,720],["Q",759,650.5,740,682],["Q",778,581,778,619],["L",778,0],["L",645,0],["L",645,242],["Z"],["M",190,374],["L",645,374],["L",645,575],["Q",633,587,645,587],["L",202,587],["Q",190,575,190,587],["Z"]]],"B":[832,[["M",779,139],["Q",760,69.5,779,101],["Q",709,19,741,38],["Q",639,0,677,0],["L",59,0],["L",59,720],["L",611,720],["Q",680.5,701,649,720],["Q",731,650.5,712,682],["Q",750,581,750,619],["L",750,440],["Q",741,392,750,412],["Q",768.5,344,758,369],["Q",779,294,779,319],["Z"],["M",203,433],["L",605,433],["Q",616,445,616,433],["L",616,575],["Q",605,587,616,587],["L",203,587],["Q",191,575,191,587],["L",191,445],["Q",203,433,191,433],["Z"],["M",203,133],["L",634,133],["Q",646,145,646,133],["L",646,288],["Q",634,300,646,300],["L",203,300],["Q",191,288,191,300],["L",191,145],["Q",203,133,191,133],["Z"]]],"C":[822,[["M",195,0],["Q",125.5,19,157,0],["Q",75,69.5,94,38],["Q",56,139,56,101],["L",56,581],["Q",75,650.5,56,619],["Q",125.5,701,94,682],["Q",195,720,157,720],["L",774,720],["L",774,587],["L",223,587],["Q",188,552,188,587],["L",188,168],["Q",223,133,188,133],["L",774,133],["L",774,0],["Z"]]],"D":[834,[["M",58,0],["L",58,720],["L",638,720],["Q",708,701,676,720],["Q",759,650.5,740,682],["Q",778,581,778,619],["L",778,139],["Q",759,69.5,778,101],["Q",708,19,740,38],["Q",638,0,676,0],["Z"],["M",201,133],["L",633,133],["Q",645,145,645,133],["L",645,575],["Q",633,587,645,587],["L",201,587],["Q",189,575,189,587],["L",189,145],["Q",201,133,189,133],["Z"]]],"E":[766,[["M",58,0],["L",58,720],["L",721,720],["L",721,587],["L",191,587],["L",191,427],["L",617,427],["L",617,294],["L",191,294],["L",191,133],["L",721,133],["L",721,0],["Z"]]],"F":[723,[["M",58,0],["L",58,720],["L",721,720],["L",721,587],["L",191,587],["L",191,427],["L",617,427],["L",617,294],["L",191,294],["L",191,0],["Z"]]],"G":[830,[["M",195,0],["Q",125.5,19,157,0],["Q",75,69.5,94,38],["Q",56,139,56,101],["L",56,581],["Q",75,650.5,56,619],["Q",125.5,701,94,682],["Q",195,720,157,720],["L",636,720],["Q",706,701,674,720],["Q",757,650.5,738,682],["Q",776,581,776,619],["L",776,525],["L",643,525],["L",643,575],["Q",631,587,643,587],["L",200,587],["Q",188,575,188,587],["L",188,145],["Q",200,133,188,133],["L",631,133],["Q",643,145,643,133],["L",643,275],["L",480,275],["L",480,408],["L",776,408],["L",776,139],["Q",757,69.5,776,101],["Q",706,19,738,38],["Q",636,0,674,0],["Z"]]],"H":[851,[["M",57,0],["L",57,720],["L",189,720],["L",189,427],["L",661,427],["L",661,720],["L",793,720],["L",793,0],["L",661,0],["L",661,294],["L",189,294],["L",189,0],["Z"]]],"I":[214,[["M",42,0],["L",42,720],["L",173,720],["L",173,0],["Z"]]],"J":[780,[["M",143,0],["Q",73.5,19,105,0],["Q",23,69.5,42,38],["Q",4,139,4,101],["L",4,221],["L",136,221],["L",136,145],["Q",148,133,136,133],["L",579,133],["Q",591,145,591,133],["L",591,720],["L",724,720],["L",724,139],["Q",705,69.5,724,101],["Q",654.5,19,686,38],["Q",585,0,623,0],["Z"]]],"K":[797,[["M",57,0],["L",57,720],["L",190,720],["L",190,427],["L",359,427],["L",605,720],["L",749,720],["L",749,682],["L",479,360],["L",750,38],["L",750,0],["L",605,0],["L",359,294],["L",190,294],["L",190,0],["Z"]]],"L":[779,[["M",57,0],["L",57,721],["L",189,721],["L",189,133],["L",777,133],["L",777,0],["Z"]]],"M":[928,[["M",56,0],["L",56,720],["L",201,720],["L",462,409],["L",722,720],["L",868,720],["L",868,0],["L",735,0],["L",735,528],["L",462,203],["L",188,527],["L",188,0],["Z"]]],"N":[832,[["M",56,0],["L",56,720],["L",201,720],["L",643,194],["L",643,720],["L",776,720],["L",776,0],["L",631,0],["L",188,527],["L",188,0],["Z"]]],"O":[828,[["M",193,0],["Q",123.5,19,155,0],["Q",73,69.5,92,38],["Q",54,139,54,101],["L",54,581],["Q",73,650.5,54,619],["Q",123.5,701,92,682],["Q",193,720,155,720],["L",635,720],["Q",704.5,701,673,720],["Q",755,650.5,736,682],["Q",774,581,774,619],["L",774,139],["Q",755,69.5,774,101],["Q",704.5,19,736,38],["Q",635,0,673,0],["Z"],["M",198,133],["L",629,133],["Q",641,145,641,133],["L",641,575],["Q",629,587,641,587],["L",198,587],["Q",186,575,186,587],["L",186,145],["Q",198,133,186,133],["Z"]]],"P":[791,[["M",56,0],["L",56,719],["L",636,719],["Q",706,700,674,719],["Q",757,649.5,738,681],["Q",776,580,776,618],["L",776,386],["Q",757,316.5,776,348],["Q",706,266,738,285],["Q",636,247,674,247],["L",188,246],["L",188,0],["Z"],["M",200,380],["L",631,380],["Q",643,391,643,380],["L",643,575],["Q",631,587,643,587],["L",200,587],["Q",188,575,188,587],["L",188,391],["Q",200,380,188,380],["Z"]]],"Q":[884,[["M",193,0],["Q",123.5,19,155,0],["Q",73,69.5,92,38],["Q",54,139,54,101],["L",54,581],["Q",73,650.5,54,619],["Q",123.5,701,92,682],["Q",193,720,155,720],["L",635,720],["Q",704.5,701,673,720],["Q",755,650.5,736,682],["Q",774,581,774,619],["L",774,133],["L",860,133],["L",860,0],["Z"],["M",198,133],["L",629,133],["Q",641,145,641,133],["L",641,575],["Q",629,587,641,587],["L",198,587],["Q",186,575,186,587],["L",186,145],["Q",198,133,186,133],["Z"]]],"R":[825,[["M",56,0],["L",56,719],["L",636,719],["Q",706,700,674,719],["Q",757,649.5,738,681],["Q",776,580,776,618],["L",776,386],["Q",757,316.5,776,348],["Q",706,266,738,285],["Q",636,247,674,247],["L",596,247],["L",774,37],["L",774,0],["L",630,0],["L",423,246],["L",188,246],["L",188,0],["Z"],["M",200,380],["L",631,380],["Q",643,391,643,380],["L",643,575],["Q",631,587,643,587],["L",200,587],["Q",188,575,188,587],["L",188,391],["Q",200,380,188,380],["Z"]]],"S":[826,[["M",192,0],["Q",122.5,19,154,0],["Q",72,69.5,91,38],["Q",53,139,53,101],["L",53,194],["L",185,194],["L",185,145],["Q",197,133,185,133],["L",628,133],["Q",640,145,640,133],["L",640,282],["Q",628,294,640,294],["L",192,294],["Q",122.5,312.5,154,294],["Q",72,363,91,331],["Q",53,433,53,395],["L",53,581],["Q",72,650.5,53,619],["Q",122.5,701,91,682],["Q",192,720,154,720],["L",634,720],["Q",703.5,701,672,720],["Q",754,650.5,735,682],["Q",773,581,773,619],["L",773,526],["L",640,526],["L",640,575],["Q",628,587,640,587],["L",197,587],["Q",185,575,185,587],["L",185,438],["Q",197,427,185,427],["L",634,427],["Q",703.5,408,672,427],["Q",754,357,735,389],["Q",773,287,773,325],["L",773,139],["Q",754,69.5,773,101],["Q",703.5,19,735,38],["Q",634,0,672,0],["Z"]]],"T":[759,[["M",447,0],["L",314,0],["L",314,587],["L",20,587],["L",20,720],["L",740,720],["L",740,587],["L",447,587],["Z"]]],"U":[828,[["M",193,0],["Q",123.5,19,155,0],["Q",73,69.5,92,38],["Q",54,139,54,101],["L",54,720],["L",186,720],["L",186,145],["Q",198,133,186,133],["L",629,133],["Q",641,145,641,133],["L",641,720],["L",774,720],["L",774,139],["Q",755,69.5,774,101],["Q",704.5,19,736,38],["Q",635,0,673,0],["Z"]]],"V":[1003,[["M",570,0],["L",452,0],["L",35,720],["L",189,720],["L",511,160],["L",834,720],["L",987,720],["Z"]]],"W":[1179,[["M",401,0],["L",297,0],["L",35,720],["L",175,720],["L",349,245],["L",523,720],["L",652,720],["L",826,245],["L",999,720],["L",1140,720],["L",878,0],["L",774,0],["L",587,510],["Z"]]],"X":[812,[["M",189,0],["L",46,0],["L",46,37],["L",317,360],["L",46,683],["L",46,720],["L",189,720],["L",405,464],["L",619,720],["L",763,720],["L",763,683],["L",491,360],["L",763,38],["L",763,0],["L",619,0],["L",404,255],["Z"]]],"Y":[806,[["M",469,0],["L",336,0],["L",336,270],["L",4,720],["L",160,720],["L",403,415],["L",643,720],["L",802,720],["L",469,269],["Z"]]],"Z":[821,[["M",771,0],["L",51,0],["L",51,144],["L",578,587],["L",51,587],["L",51,720],["L",771,720],["L",771,576],["L",244,133],["L",771,133],["Z"]]],"a":[694,[["M",190,0],["Q",120.5,19,152,0],["Q",70.5,69,89,38],["Q",52,138,52,100],["L",52,356],["L",510,356],["L",510,437],["Q",498,449,510,449],["L",52,449],["L",52,580],["L",503,580],["Q",572.5,561,541,580],["Q",622.5,511,604,542],["Q",641,442,641,480],["L",641,0],["Z"],["M",195,131],["L",510,131],["L",510,238],["L",183,238],["L",183,143],["Q",195,131,183,131],["Z"]]],"b":[667,[["M",505,0],["L",54,0],["L",54,770],["L",185,770],["L",185,580],["L",505,580],["Q",574.5,561,543,580],["Q",624.5,511,606,542],["Q",643,442,643,480],["L",643,138],["Q",624.5,69,643,100],["Q",574.5,19,606,38],["Q",505,0,543,0],["Z"],["M",197,131],["L",500,131],["Q",512,143,512,131],["L",512,437],["Q",500,449,512,449],["L",197,449],["Q",185,437,185,449],["L",185,143],["Q",197,131,185,131],["Z"]]],"c":[695,[["M",189,0],["Q",120,19,151,0],["Q",70,69,89,38],["Q",51,138,51,100],["L",51,442],["Q",70,511,51,480],["Q",120,561,89,542],["Q",189,580,151,580],["L",639,580],["L",639,449],["L",194,449],["Q",182,437,182,449],["L",182,143],["Q",194,131,182,131],["L",640,131],["L",640,0],["Z"]]],"d":[667,[["M",161,0],["Q",91.5,19,123,0],["Q",41.5,69,60,38],["Q",23,138,23,100],["L",23,442],["Q",41.5,511,23,480],["Q",91.5,561,60,542],["Q",161,580,123,580],["L",482,580],["L",482,770],["L",613,770],["L",613,0],["Z"],["M",167,131],["L",470,131],["Q",482,143,482,131],["L",482,437],["Q",470,449,482,449],["L",167,449],["Q",155,437,155,449],["L",155,143],["Q",167,131,155,131],["Z"]]],"e":[692,[["M",189,0],["Q",120,19,151,0],["Q",70,69,89,38],["Q",51,138,51,100],["L",51,442],["Q",70,511,51,480],["Q",120,561,89,542],["Q",189,580,151,580],["L",502,580],["Q",571.5,561,540,580],["Q",621.5,511,603,542],["Q",640,442,640,480],["L",640,224],["L",182,224],["L",182,143],["Q",194,131,182,131],["L",640,131],["L",640,0],["Z"],["M",182,342],["L",509,342],["L",509,437],["Q",497,449,509,449],["L",194,449],["Q",182,437,182,449],["Z"]]],"f":[430,[["M",184,0],["L",53,0],["L",53,632],["Q",71.5,701.5,53,670],["Q",121.5,751.5,90,733],["Q",191,770,153,770],["L",410,770],["L",410,638],["L",196,638],["Q",184,626,184,638],["L",184,580],["L",410,580],["L",410,449],["L",184,449],["Z"]]],"g":[683,[["M",493,-229],["L",138,-229],["L",138,-97],["L",487,-97],["Q",499,-85,499,-97],["L",499,0],["L",179,0],["Q",110,19,141,0],["Q",60,69,79,38],["Q",41,138,41,100],["L",41,442],["Q",60,511,41,480],["Q",110,561,79,542],["Q",179,580,141,580],["L",493,580],["Q",562,561,531,580],["Q",611.5,511,593,542],["Q",630,442,630,480],["L",630,-91],["Q",611.5,-160.5,630,-129],["Q",562,-210.5,593,-192],["Q",493,-229,531,-229],["Z"],["M",184,131],["L",487,131],["Q",499,143,499,131],["L",499,437],["Q",487,449,499,449],["L",184,449],["Q",172,437,172,449],["L",172,143],["Q",184,131,172,131],["Z"]]],"h":[668,[["M",185,0],["L",54,0],["L",54,770],["L",185,770],["L",185,580],["L",505,580],["Q",574,561,543,580],["Q",624,511,605,542],["Q",643,442,643,480],["L",643,0],["L",512,0],["L",512,437],["Q",500,449,512,449],["L",197,449],["Q",185,437,185,449],["Z"]]],"i":[222,[["M",183,638],["L",52,638],["L",52,770],["L",183,770],["Z"],["M",183,0],["L",52,0],["L",52,580],["L",183,580],["Z"]]],"j":[239,[["M",201,638],["L",70,638],["L",70,770],["L",201,770],["Z"],["M",63,-219],["L",-187,-219],["L",-187,-87],["L",58,-87],["Q",70,-75,70,-87],["L",70,580],["L",201,580],["L",201,-81],["Q",182.5,-150.5,201,-119],["Q",132.5,-200.5,164,-182],["Q",63,-219,101,-219],["Z"]]],"k":[646,[["M",185,0],["L",54,0],["L",54,770],["L",185,770],["L",185,356],["L",288,356],["L",495,580],["L",635,580],["L",635,544],["L",404,290],["L",634,36],["L",634,0],["L",495,0],["L",288,224],["L",185,224],["Z"]]],"l":[326,[["M",190,0],["Q",121,19,152,0],["Q",71,69,90,38],["Q",52,138,52,100],["L",52,771],["L",184,771],["L",184,143],["Q",196,131,184,131],["L",307,131],["L",307,0],["Z"]]],"m":[978,[["M",185,0],["L",54,0],["L",54,580],["L",773,580],["Q",842.5,561,811,580],["Q",892.5,511,874,542],["Q",911,442,911,480],["L",911,0],["L",781,0],["L",781,437],["Q",768,449,781,449],["L",561,449],["Q",549,437,549,449],["L",549,0],["L",417,0],["L",417,437],["Q",405,449,417,449],["L",197,449],["Q",185,437,185,449],["Z"]]],"n":[696,[["M",185,0],["L",54,0],["L",54,580],["L",505,580],["Q",574.5,561,543,580],["Q",624.5,511,606,542],["Q",643,442,643,480],["L",643,0],["L",512,0],["L",512,437],["Q",500,449,512,449],["L",197,449],["Q",185,437,185,449],["Z"]]],"o":[692,[["M",189,0],["Q",120,19,151,0],["Q",70,69,89,38],["Q",51,138,51,100],["L",51,442],["Q",70,511,51,480],["Q",120,561,89,542],["Q",189,580,151,580],["L",502,580],["Q",571.5,561,540,580],["Q",621.5,511,603,542],["Q",640,442,640,480],["L",640,138],["Q",621.5,69,640,100],["Q",571.5,19,603,38],["Q",502,0,540,0],["Z"],["M",194,131],["L",497,131],["Q",509,143,509,131],["L",509,437],["Q",497,449,509,449],["L",194,449],["Q",182,437,182,449],["L",182,143],["Q",194,131,182,131],["Z"]]],"p":[664,[["M",185,-230],["L",54,-230],["L",54,580],["L",505,580],["Q",574.5,561,543,580],["Q",624.5,511,606,542],["Q",643,442,643,480],["L",643,138],["Q",624.5,69,643,100],["Q",574.5,19,606,38],["Q",505,0,543,0],["L",185,0],["Z"],["M",197,131],["L",500,131],["Q",512,143,512,131],["L",512,437],["Q",500,449,512,449],["L",197,449],["Q",185,437,185,449],["L",185,143],["Q",197,131,185,131],["Z"]]],"q":[664,[["M",610,-230],["L",479,-230],["L",479,0],["L",158,0],["Q",88.5,19,120,0],["Q",38.5,69,57,38],["Q",20,138,20,100],["L",20,442],["Q",38.5,511,20,480],["Q",88.5,561,57,542],["Q",158,580,120,580],["L",610,580],["Z"],["M",164,131],["L",467,131],["Q",479,143,479,131],["L",479,437],["Q",467,449,479,449],["L",164,449],["Q",152,437,152,449],["L",152,143],["Q",164,131,152,131],["Z"]]],"r":[522,[["M",183,0],["L",52,0],["L",52,442],["Q",71,511,52,480],["Q",121,561,90,542],["Q",190,580,152,580],["L",512,580],["L",512,449],["L",195,449],["Q",183,437,183,449],["Z"]]],"s":[686,[["M",186,0],["Q",117,19,148,0],["Q",67,69,86,38],["Q",48,138,48,100],["L",48,160],["L",179,160],["L",179,143],["Q",191,131,179,131],["L",494,131],["Q",506,143,506,131],["L",506,212],["Q",494,224,506,224],["L",186,224],["Q",117,243,148,224],["Q",67,293,86,262],["Q",48,362,48,324],["L",48,442],["Q",67,511,48,480],["Q",117,561,86,542],["Q",186,580,148,580],["L",499,580],["Q",568.5,561,537,580],["Q",619,511,600,542],["Q",638,442,638,480],["L",638,420],["L",506,420],["L",506,437],["Q",494,449,506,449],["L",191,449],["Q",179,437,179,449],["L",179,368],["Q",191,356,179,356],["L",499,356],["Q",568.5,337,537,356],["Q",619,287,600,318],["Q",638,218,638,256],["L",638,138],["Q",619,69,638,100],["Q",568.5,19,600,38],["Q",499,0,537,0],["Z"]]],"t":[438,[["M",191,0],["Q",121.5,19,153,0],["Q",71.5,69,90,38],["Q",53,138,53,100],["L",53,758],["L",184,758],["L",184,580],["L",410,580],["L",410,449],["L",184,449],["L",184,143],["Q",196,131,184,131],["L",410,131],["L",410,0],["Z"]]],"u":[695,[["M",191,0],["Q",121.5,19,153,0],["Q",71.5,69,90,38],["Q",53,138,53,100],["L",53,580],["L",184,580],["L",184,143],["Q",196,131,184,131],["L",499,131],["Q",511,143,511,131],["L",511,580],["L",642,580],["L",642,138],["Q",623.5,69,642,100],["Q",573.5,19,605,38],["Q",504,0,542,0],["Z"]]],"v":[790,[["M",460,0],["L",340,0],["L",21,580],["L",172,580],["L",401,159],["L",629,580],["L",780,580],["Z"]]],"w":[1059,[["M",365,0],["L",263,0],["L",35,580],["L",174,580],["L",315,238],["L",463,580],["L",599,580],["L",757,236],["L",888,580],["L",1027,580],["L",809,0],["L",707,0],["L",532,387],["Z"]]],"x":[692,[["M",188,0],["L",46,0],["L",46,35],["L",259,295],["L",46,545],["L",46,580],["L",188,580],["L",344,396],["L",500,580],["L",642,580],["L",642,545],["L",429,295],["L",642,35],["L",642,0],["L",501,0],["L",344,192],["Z"]]],"y":[685,[["M",494,-215],["L",139,-215],["L",139,-83],["L",488,-83],["Q",500,-71,500,-83],["L",500,0],["L",180,0],["Q",111,19,142,0],["Q",61,69,80,38],["Q",42,138,42,100],["L",42,578],["L",173,578],["L",173,143],["Q",185,131,173,131],["L",488,131],["Q",500,143,500,131],["L",500,578],["L",631,578],["L",631,-77],["Q",612.5,-146.5,631,-115],["Q",563,-196.5,594,-178],["Q",494,-215,532,-215],["Z"]]],"z":[698,[["M",643,0],["L",54,0],["L",54,143],["L",450,449],["L",54,449],["L",54,580],["L",643,580],["L",643,437],["L",247,131],["L",643,131],["Z"]]],".":[227,[["M",185,0],["L",54,0],["L",54,131],["L",185,131],["Z"]]],"_":[828,[["M",768,-132],["L",54,-132],["L",54,-1],["L",768,-1],["Z"]]],"-":[517,[["M",468,230],["L",59,230],["L",59,361],["L",468,361],["Z"]]]};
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
  const state=recoveryState(r);
  parent.addSpacer(5);
  line(parent,tr("RECOVERY",l),tr(state==="bad"?"DEGRADED":state==="good"?"HEALTHY":"UNKNOWN",l),
    host.state!=="fresh"?C.muted:state==="bad"?C.warn:state==="good"?C.good:C.unknown);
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
  disk.addSpacer(3);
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
  const hosts=selector?view.hosts.filter(h=>h.name===selector):
    [...view.hosts].sort((a,b)=>a.name<b.name?-1:a.name>b.name?1:0);
  const head=stack(w,true);txt(head,"HOMELAB SENTINEL",family==="small"?10:12,C.text,true);
  head.addSpacer();if(demo)txt(head,"DEMO",9,C.warn,true);
  w.addSpacer(7);
  if(!hosts.length){txt(w,tr("No snapshot",lang),12,C.muted);w.addSpacer();line(w,tr("Read only",lang),clockTime(view.at),C.muted,9);return w;}
  const multi=hosts.length>1&&family!=="small";
  if(!multi){
    single(w,hosts[0],family,hostAccent(prefs,hosts[0].name,prefs.color),lang);
    if(hosts.length>1)txt(w,"+"+(hosts.length-1)+" "+tr("more",lang),9,C.muted);
  } else {
    const row=stack(w,true);
    compactCard(row,hosts[0],hostAccent(prefs,hosts[0].name,prefs.color),lang);row.addSpacer(7);
    compactCard(row,hosts[1],hostAccent(prefs,hosts[1].name,PALETTE[1]),lang);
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
    "User-Agent":"Homelab-Sentinel-Scriptable/"+VERSION,"Cache-Control":"no-cache"};
  const raw=await r.loadString();
  if(r.response?.statusCode!==200||typeof raw!=="string"||raw.length>2300000)
    throw Error("API unavailable");
  return model(JSON.parse(raw));
}
async function setup(){
  // Retain local appearance preferences on connection reconfiguration. A
  // damaged or missing old setting must not prevent entering a new connection.
  let previous;try{previous=loadPrefs();}catch{}
  const a=new Alert();a.title="Homelab Sentinel OSS";
  a.message="Enter your own HTTPS Worker origin and its dedicated READ_TOKEN. No write token. The settings stay in Scriptable Keychain.";
  a.addTextField("https://your-worker.example.com","");
  a.addSecureTextField("Read token (64 hex characters)","");
  a.addTextField("Host color (#RRGGBB)",previous?.color||PALETTE[0]);
  a.addTextField("Language (en/de)",previous?.lang||"en");a.addAction("Verify and save");a.addCancelAction("Cancel");
  if(await a.presentAlert()!==0)return;
  try{
    const p=settings({origin:a.textFieldValue(0),token:a.textFieldValue(1).trim(),
      color:a.textFieldValue(2).trim(),lang:a.textFieldValue(3).trim().toLowerCase(),
      hostColors:previous?.hostColors||{}});
    await fetchModel(p);Keychain.set(KEY,JSON.stringify(p));
    const ok=new Alert();ok.title="Connected";ok.message="Read-only API verified. Settings saved.";ok.addAction("OK");await ok.presentAlert();
  }catch{
    const fail=new Alert();fail.title="Setup failed";fail.message="Check HTTPS origin, read token and API availability. Previous settings were not changed.";fail.addAction("OK");await fail.presentAlert();
  }
}
async function configureColors(){
  let previous;try{previous=loadPrefs();}catch{}
  if(!previous){
    const missing=new Alert();missing.title="No saved connection";
    missing.message="Run Configure connection first.";missing.addAction("OK");
    await missing.presentAlert();return;
  }
  const a=new Alert();a.title="Configure host colors";
  a.message='Use exact host identifiers and #RRGGBB colors, e.g. {"node-a":"#00FFFF","node-b":"#FFB000"}. Blank or {} clears overrides. Host colors do not change status colors.';
  a.addTextField("Fallback color (#RRGGBB)",previous.color);
  a.addTextField("Per-host colors (JSON)",JSON.stringify(previous.hostColors));
  a.addAction("Save colors");a.addCancelAction("Cancel");
  if(await a.presentAlert()!==0)return;
  try{
    const p=settings({...previous,color:a.textFieldValue(0).trim(),
      hostColors:parseHostColors(a.textFieldValue(1))});
    // Appearance only: retain the existing origin, language and READ_TOKEN.
    // No API request, token input or token display is necessary.
    Keychain.set(KEY,JSON.stringify(p));
  }catch{
    const fail=new Alert();fail.title="Colors not saved";
    fail.message="Enter a valid #RRGGBB fallback and a JSON object with up to 32 host identifiers and #RRGGBB values.";
    fail.addAction("OK");await fail.presentAlert();return;
  }
  const ok=new Alert();ok.title="Colors saved";ok.addAction("OK");await ok.presentAlert();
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
  menu.addAction("Configure host colors");
  menu.addDestructiveAction("Remove saved connection");menu.addCancelAction("Cancel");
  const choice=await menu.presentSheet();
  if(choice===0)await setup();
  if(choice===4)await configureColors();
  if(choice===5){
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
