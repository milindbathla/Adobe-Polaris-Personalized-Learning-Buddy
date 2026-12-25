import { Archive, ArchiveRestore, ChevronDown, EllipsisVertical, Pencil, Pin, PinOff, Plus, Search, Trash2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/cn";
import { countLabel, GROUPS, groupOf, whenLabel } from "./format";
import { removeChat, updateChat } from "./store";
import type { Chat } from "./types";

const MENU_ITEM = "flex h-10 items-center gap-3 rounded-lg px-2.5 text-left text-[15px] text-[#222] hover:bg-fill";
const ICON_BTN = "grid size-9 shrink-0 place-items-center rounded-full bg-fill text-sub hover:bg-[#ebebeb] hover:text-ink";

/** Slide-in list of earlier chats with search and a menu per chat (rename, pin, archive, remove). */
export function HistoryPanel({ open, chats, activeId, onClose, onOpenChat, onNewChat, onRemoved }: {
  open: boolean;
  chats: Chat[];
  activeId: string | null;
  onClose: () => void;
  onOpenChat: (id: string) => void;
  onNewChat: () => void;
  onRemoved: (id: string) => void;
}) {
  const [q, setQ] = useState("");
  const [menuId, setMenuId] = useState<string | null>(null);
  const [renId, setRenId] = useState<string | null>(null);
  const [rmId, setRmId] = useState<string | null>(null);
  const [showArchived, setShowArchived] = useState(false);
  // "Now" for the group labels; set once per mount, which is enough for a panel that is opened and closed.
  const [now] = useState(Date.now);
  const panel = useRef<HTMLElement>(null);

  useEffect(() => {
    if (open) panel.current?.focus();
  }, [open]);

  const query = q.trim().toLowerCase();
  const match = (c: Chat) => !query || c.title.toLowerCase().includes(query);
  const byRecent = (a: Chat, b: Chat) => b.updatedAt - a.updatedAt;
  const live = chats.filter((c) => !c.archived && match(c)).sort(byRecent);
  const archivedAll = chats.filter((c) => c.archived);
  const archived = archivedAll.filter(match).sort(byRecent);
  const archivedOpen = showArchived || (query !== "" && archived.length > 0);

  const groups: { label: string; rows: Chat[] }[] = [];
  const pinned = live.filter((c) => c.pinned);
  if (pinned.length) groups.push({ label: "Pinned", rows: pinned });
  for (const g of GROUPS) {
    const rows = live.filter((c) => !c.pinned && groupOf(c.updatedAt, now) === g);
    if (rows.length) groups.push({ label: g, rows });
  }
  if (archivedOpen && archived.length) groups.push({ label: "Archived", rows: archived });

  function close() {
    setMenuId(null);
    setRenId(null);
    setRmId(null);
    onClose();
  }

  function closeMenu(restoreFocus: boolean) {
    const id = menuId;
    setMenuId(null);
    if (restoreFocus && id) requestAnimationFrame(() => document.getElementById(`ask-kebab-${id}`)?.focus());
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key !== "Escape") return;
    e.stopPropagation();
    if (menuId) closeMenu(true);
    else if (rmId) setRmId(null);
    else close();
  }

  let index = 0;
  return (
    <>
      <div aria-hidden onClick={close}
        className={cn("absolute inset-0 z-20 bg-ink/[0.18] transition-opacity duration-[250ms]", open ? "opacity-100" : "pointer-events-none opacity-0")} />
      <aside ref={panel} id="ask-history" role="dialog" aria-label="Chat history" tabIndex={-1} onKeyDown={onKeyDown}
        className={cn("absolute inset-y-0 right-0 z-30 flex w-[380px] max-w-full flex-col border-l border-[#e6e6e6] bg-surface shadow-[-16px_0_40px_rgba(0,0,0,0.08)] outline-none duration-[250ms]",
          // visibility is only delayed on the way out: a panel still "hidden" cannot take the focus (and Esc)
          open ? "visible translate-x-0 transition-transform" : "invisible translate-x-full transition-[transform,visibility]")}>
        <div className="flex shrink-0 items-center gap-2 pt-5 pr-4 pb-3 pl-5">
          <h2 className="mr-auto text-xl font-extrabold text-ink">Chat history</h2>
          <button type="button" data-no-motion aria-label="Close chat history" onClick={close} className={ICON_BTN}><X aria-hidden className="size-[18px]" /></button>
        </div>
        <div className="flex shrink-0 flex-col gap-2.5 px-4 pb-3">
          <label className="flex h-10 items-center gap-2 rounded-full bg-fill px-3.5 text-sub">
            <Search aria-hidden className="size-4 shrink-0" />
            <input aria-label="Search chats" placeholder="Search chats" value={q} onChange={(e) => setQ(e.target.value)}
              className="min-w-0 flex-1 bg-transparent text-[15px] text-ink outline-none" />
          </label>
          <button type="button" onClick={() => { onNewChat(); close(); }} className="flex h-10 items-center justify-center gap-2 rounded-full bg-ink text-[15px] font-semibold text-white hover:bg-text">
            <Plus aria-hidden className="size-[18px]" />New chat
          </button>
        </div>
        <div className="relative flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto px-3 pt-1 pb-4 [scrollbar-color:#d6d6d6_transparent] [scrollbar-width:thin]">
          {groups.length === 0 && (
            <p role="status" className="px-2 py-6 text-center text-[15px] text-sub">{query ? "No chats match your search." : "No chats yet. Ask Polaris something to start one."}</p>
          )}
          {groups.map((g) => (
            <div key={g.label} className="flex flex-col gap-0.5">
              <h3 className="px-3 pb-1.5 text-xs font-bold tracking-[0.05em] text-[#6e6e6e] uppercase">{g.label}</h3>
              {g.rows.map((c) => {
                const up = index++ > 4;
                const isActive = c.id === activeId;
                const menuOn = menuId === c.id;
                return (
                  <div key={c.id} className={cn("relative flex min-h-14 items-center gap-1 rounded-xl pr-1 pl-3 hover:bg-fill", menuOn ? "z-[6]" : "z-[1]", isActive && "bg-[#ebebeb] hover:bg-[#ebebeb]")}>
                    {renId === c.id ? (
                      <RenameInput initial={c.title} onDone={(title) => {
                        setRenId(null);
                        if (title) updateChat(c.id, (x) => ({ ...x, title }));
                      }} />
                    ) : rmId === c.id ? (
                      <div role="alertdialog" aria-label="Remove this chat?" className="flex min-w-0 flex-1 items-center gap-2 py-2">
                        <span className="min-w-0 flex-1 text-sm leading-[1.3] text-[#222]"><b>Remove this chat?</b> It leaves this list for good.</span>
                        <button type="button" autoFocus onClick={() => setRmId(null)} className="h-[34px] rounded-full border border-line-strong bg-surface px-3 text-sm font-semibold text-text hover:bg-fill">Cancel</button>
                        <button type="button" onClick={() => { removeChat(c.id); onRemoved(c.id); setRmId(null); }} className="h-[34px] rounded-full bg-[#c9252d] px-3.5 text-sm font-semibold text-white hover:bg-[#b0202a]">Remove</button>
                      </div>
                    ) : (
                      <>
                        <button type="button" data-no-motion aria-current={isActive ? "true" : undefined} onClick={() => { onOpenChat(c.id); close(); }}
                          className="flex min-w-0 flex-1 flex-col gap-0.5 py-2.5 text-left">
                          <span className="flex min-w-0 items-center gap-1.5">
                            {c.pinned && <Pin aria-label="Pinned" className="size-3.5 shrink-0 text-[#2c4bd9]" />}
                            <span className={cn("truncate text-[15px] leading-[1.3] text-ink", isActive ? "font-bold" : "font-semibold")}>{c.title}</span>
                          </span>
                          <span className="truncate text-[13px] text-muted">{whenLabel(c.updatedAt, now)} · {countLabel(c.messages.length)}</span>
                        </button>
                        <button type="button" data-no-motion id={`ask-kebab-${c.id}`} aria-label={`Options for ${c.title}`} aria-haspopup="menu" aria-expanded={menuOn}
                          onClick={() => setMenuId(menuOn ? null : c.id)}
                          className="grid size-9 shrink-0 place-items-center rounded-full text-sub hover:bg-[#e4e4e4] hover:text-ink">
                          <EllipsisVertical aria-hidden className="size-5" />
                        </button>
                        {menuOn && (
                          <RowMenu up={up} chat={c} onClose={() => closeMenu(true)}
                            onRename={() => { setMenuId(null); setRenId(c.id); }}
                            onPin={() => { updateChat(c.id, (x) => ({ ...x, pinned: !x.pinned })); closeMenu(true); }}
                            onArchive={() => { updateChat(c.id, (x) => ({ ...x, archived: !x.archived, pinned: false })); setMenuId(null); }}
                            onRemove={() => { setMenuId(null); setRmId(c.id); }} />
                        )}
                      </>
                    )}
                  </div>
                );
              })}
            </div>
          ))}
          {archivedAll.length > 0 && (
            <button type="button" aria-expanded={archivedOpen} onClick={() => setShowArchived(!showArchived)}
              className="flex h-10 items-center gap-2 rounded-xl px-3 text-sm font-semibold text-sub hover:bg-fill">
              <ChevronDown aria-hidden className={cn("size-4 transition-transform", !archivedOpen && "-rotate-90")} />Archived ({archivedAll.length})
            </button>
          )}
        </div>
        {/* Clicking anywhere outside an open menu closes it (the open row sits above this layer). */}
        {menuId && <div aria-hidden onClick={() => closeMenu(false)} className="absolute inset-0 z-[5]" />}
      </aside>
    </>
  );
}

function RowMenu({ up, chat, onClose, onRename, onPin, onArchive, onRemove }: {
  up: boolean; chat: Chat; onClose: () => void; onRename: () => void; onPin: () => void; onArchive: () => void; onRemove: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.querySelector<HTMLElement>("[role=menuitem]")?.focus();
  }, []);

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "Tab") {
      e.preventDefault();
      return onClose();
    }
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const items = Array.from(ref.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ?? []);
    const at = items.indexOf(document.activeElement as HTMLElement);
    items[(at + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length]?.focus();
  }

  return (
    <div ref={ref} role="menu" aria-label="Chat options" onKeyDown={onKeyDown}
      className={cn("absolute right-1.5 z-[8] flex w-[212px] flex-col rounded-[14px] border border-[#e6e6e6] bg-surface p-1.5 shadow-[0_12px_32px_rgba(0,0,0,0.14)]", up ? "bottom-[46px]" : "top-[46px]")}>
      <button type="button" role="menuitem" className={MENU_ITEM} onClick={onRename}><Pencil aria-hidden className="size-[18px]" />Rename chat</button>
      <button type="button" role="menuitem" className={MENU_ITEM} onClick={onPin}>
        {chat.pinned ? <PinOff aria-hidden className="size-[18px]" /> : <Pin aria-hidden className="size-[18px]" />}{chat.pinned ? "Unpin from top" : "Pin to top"}
      </button>
      <button type="button" role="menuitem" className={MENU_ITEM} onClick={onArchive}>
        {chat.archived ? <ArchiveRestore aria-hidden className="size-[18px]" /> : <Archive aria-hidden className="size-[18px]" />}{chat.archived ? "Unarchive" : "Archive"}
      </button>
      <span aria-hidden className="mx-1.5 my-1 h-px bg-[#ebebeb]" />
      <button type="button" role="menuitem" className={cn(MENU_ITEM, "text-[#c9252d] hover:bg-red-soft")} onClick={onRemove}><Trash2 aria-hidden className="size-[18px]" />Remove chat</button>
    </div>
  );
}

/** Enter or leaving the box saves the name (an empty name keeps the old one); Escape cancels. */
function RenameInput({ initial, onDone }: { initial: string; onDone: (title: string | null) => void }) {
  const [value, setValue] = useState(initial);
  const done = useRef(false);
  const finish = (title: string | null) => {
    if (done.current) return;
    done.current = true;
    onDone(title);
  };
  return (
    <input aria-label="Chat name" value={value} maxLength={120} autoFocus onFocus={(e) => e.currentTarget.select()}
      onChange={(e) => setValue(e.target.value)} onBlur={() => finish(value.trim() || null)}
      onKeyDown={(e) => {
        if (e.key === "Enter") { e.preventDefault(); finish(value.trim() || null); }
        else if (e.key === "Escape") { e.stopPropagation(); finish(null); }
      }}
      className="m-2 ml-0 h-10 min-w-0 flex-1 rounded-[10px] border-2 border-accent bg-surface px-3 text-[15px] font-semibold text-ink outline-none" />
  );
}
