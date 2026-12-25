/** Course titles as the catalogue stores them are often in the wrong case ("Mechanics Of Solids").
 *  This puts them in plain title case: small words lower-case, known acronyms upper-case, codes like ESC201 untouched. */
const SMALL = new Set(["to", "of", "and", "in", "for", "the", "a", "an", "on", "with", "or"]);
const ACRONYMS = new Set(["ESC", "ESO", "CS", "MTH", "PHY", "NPTEL", "SDE", "DP", "UI", "IT", "AI", "ML", "CAD", "VLSI", "DSA", "OS", "DBMS", "HSS", "SPI", "CPI", "II", "III", "IV"]);
const SPECIAL: Record<string, string> = { che: "ChE" };

export function courseTitleCase(title: string): string {
  let start = true;
  return title.split(/(\s+)/).map((part) => {
    if (!part.trim()) return part;
    const lower = part.toLowerCase();
    const word = lower.replace(/[^a-z]/g, "");
    let out = part;
    if (/\d/.test(part)) out = part;
    else if (SPECIAL[word]) out = part.replace(/[A-Za-z]+/, SPECIAL[word]);
    else if (ACRONYMS.has(word.toUpperCase())) out = part.toUpperCase();
    else if (!start && SMALL.has(word)) out = lower;
    else out = lower.replace(/[a-z]/, (c) => c.toUpperCase());
    start = /[:+(–-]$/.test(part);
    return out;
  }).join("");
}
