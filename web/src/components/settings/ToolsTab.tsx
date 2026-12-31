"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { Bot, Plus, RefreshCw, Shield, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { useShallow } from "zustand/react/shallow";
import { api } from "@/lib/api";
import type {
  McpCallLogEntry,
  McpCatalogEntry,
  McpServerSnapshot,
  PermissionMode,
  PluginEntry,
  SkillEntry,
  ToolDescriptor,
} from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";

interface ToolsTabProps {
  isAdmin: boolean;
}

export function ToolsTab({ isAdmin }: ToolsTabProps) {
  const prefs = usePrefsStore(
    useShallow((s) => ({
      lang: s.lang,
      permissionMode: s.permissionMode,
      disabledTools: s.disabledTools,
      setPref: s.setPref,
    })),
  );
  const ru = prefs.lang !== "en";

  const [toolsList, setToolsList] = useState<ToolDescriptor[]>([]);
  const [mcpServers, setMcpServers] = useState<string[]>([]);
  const [mcpConfigured, setMcpConfigured] = useState<string[]>([]);
  const [mcpHealth, setMcpHealth] = useState<McpServerSnapshot[]>([]);
  const [mcpLogs, setMcpLogs] = useState<McpCallLogEntry[]>([]);
  const [mcpLogsOpen, setMcpLogsOpen] = useState(false);
  const [mcpProbing, setMcpProbing] = useState(false);
  const [mcpResetting, setMcpResetting] = useState("");
  const [skills, setSkills] = useState<SkillEntry[]>([]);
  const [skillName, setSkillName] = useState("");
  const [skillDesc, setSkillDesc] = useState("");
  const [skillBody, setSkillBody] = useState("");
  const [expandedSkill, setExpandedSkill] = useState("");
  const [skillQuery, setSkillQuery] = useState("");
  const [skillPluginFilter, setSkillPluginFilter] = useState("");
  const [showAllSkills, setShowAllSkills] = useState(false);
  const [plugins, setPlugins] = useState<PluginEntry[]>([]);
  const [pluginBusyId, setPluginBusyId] = useState("");
  const [mcpCatalog, setMcpCatalog] = useState<McpCatalogEntry[]>([]);
  const [mcpCatalogBusy, setMcpCatalogBusy] = useState("");
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadToolsAndSkills = useCallback(async () => {
    try {
      const [tr, sr, pr, mr] = await Promise.all([
        api.getTools(),
        api.getSkills(),
        api.getPlugins().catch(() => ({ plugins: [] as PluginEntry[] })),
        api.getMcpCatalog().catch(() => ({ servers: [] as McpCatalogEntry[] })),
      ]);
      if (!mountedRef.current) return;
      setToolsList(tr.tools || []);
      setMcpServers(tr.mcp?.servers || []);
      setMcpConfigured(tr.mcp?.configured || []);
      setMcpHealth(tr.mcp_health || []);
      setSkills(sr.skills || []);
      setPlugins(pr.plugins || []);
      setMcpCatalog(mr.servers || []);
    } catch {
      // ignore offline races
    }
  }, []);

  useEffect(() => {
    void loadToolsAndSkills();
  }, [loadToolsAndSkills]);

  const refreshMcpStatus = async (probe = false) => {
    setMcpProbing(true);
    try {
      const res = await api.getMcpStatus(probe);
      setMcpHealth(res.servers || []);
      if (probe) toast.success(ru ? "Проверка MCP выполнена" : "MCP health probe complete");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setMcpProbing(false);
    }
  };

  const handleResetMcp = async (name: string) => {
    setMcpResetting(name);
    try {
      await api.resetMcpServer(name);
      await refreshMcpStatus(false);
      toast.success(ru ? `Circuit breaker для ${name} сброшен` : `Circuit reset for ${name}`);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setMcpResetting("");
    }
  };

  const loadMcpLogs = async (server = "") => {
    try {
      const res = await api.getMcpLogs(server, 40);
      setMcpLogs(res.logs || []);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const handleSaveSkill = async () => {
    if (!skillName.trim() || !skillBody.trim()) return;
    try {
      await api.saveSkill({
        name: skillName.trim(),
        description: skillDesc.trim(),
        body: skillBody.trim(),
      });
      setSkillName("");
      setSkillDesc("");
      setSkillBody("");
      toast.success(ru ? "Навык (SKILL.md) сохранён" : "Skill saved");
      await loadToolsAndSkills();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const toggleToolEnabled = (toolName: string) => {
    const cur = new Set(prefs.disabledTools);
    if (cur.has(toolName)) cur.delete(toolName);
    else cur.add(toolName);
    prefs.setPref("disabledTools", Array.from(cur));
  };

  return (
    <div className="space-y-5">
      {/* Permission Modes */}
      <div className="space-y-2.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
        <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--muted)]">
          <Shield className="h-3.5 w-3.5 text-[var(--accent)]" />
          <span>{ru ? "Режим безопасности и прав агента" : "Agent Execution Permission Mode"}</span>
        </div>
        <div className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2 lg:grid-cols-4">
          {([
            {
              id: "auto",
              title: ru ? "Автопилот (Полный)" : "Auto (Full Access)",
              desc: ru ? "Чтение, запись файлов, команды shell, MCP и веб-поиск." : "Full shell, file writes, MCP & web.",
            },
            {
              id: "ask",
              title: ru ? "Подтверждать" : "Ask Before Write/Exec",
              desc: ru ? "Чтение свободно; запись файлов, shell и мутации MCP ждут одобрения." : "Reads allowed; writes, shell & MCP mutations ask first.",
            },
            {
              id: "no_shell",
              title: ru ? "Без терминала" : "No Shell",
              desc: ru ? "Разрешено писать файлы проекта, но shell заблокирован." : "Files allowed, shell commands blocked.",
            },
            {
              id: "safe_read",
              title: ru ? "Только чтение" : "Read-Only Audit",
              desc: ru ? "Блокирует write_file, edit_file и shell на уровне бэкенда." : "Blocks writes & shell on backend.",
            },
          ] as { id: PermissionMode; title: string; desc: string }[]).map((pm) => (
            <button
              key={pm.id}
              type="button"
              onClick={() => prefs.setPref("permissionMode", pm.id)}
              className={`cursor-pointer rounded-xl border p-3 text-left ${
                prefs.permissionMode === pm.id
                  ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--text)]"
                  : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
              }`}
            >
              <div className="font-semibold">{pm.title}</div>
              <div className="mt-1 text-[11px] opacity-80">{pm.desc}</div>
            </button>
          ))}
        </div>
      </div>

      {/* MCP Servers Health & Circuit Breakers (T-3.2) */}
      <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div>
            <div className="font-semibold text-[var(--text)]">
              {ru ? "Коннекторы MCP и Circuit Breakers" : "MCP Connectors & Circuit Breakers"}
            </div>
            <div className="text-[11px] text-[var(--muted)]">
              {ru
                ? "Живые пробы tools/list, изоляция сбоев и журнал вызовов с редакцией секретов."
                : "Live tools/list probes, circuit breaker state, and secret-redacted call history."}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              disabled={mcpProbing}
              onClick={() => void refreshMcpStatus(true)}
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs font-medium text-[var(--text)] hover:border-[var(--accent)] disabled:opacity-50"
            >
              <RefreshCw className={`h-3 w-3 ${mcpProbing ? "animate-spin motion-reduce:animate-none" : ""}`} />
              <span>{ru ? "Проверить MCP" : "Probe MCP"}</span>
            </button>
            {isAdmin && (
              <button
                type="button"
                onClick={() => {
                  const next = !mcpLogsOpen;
                  setMcpLogsOpen(next);
                  if (next) void loadMcpLogs();
                }}
                className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs font-medium text-[var(--text-2)] hover:border-[var(--accent)]"
              >
                {mcpLogsOpen ? (ru ? "Скрыть лог" : "Hide log") : ru ? "Журнал MCP" : "Call log"}
              </button>
            )}
          </div>
        </div>

        {mcpHealth.length > 0 ? (
          <div className="space-y-1.5 text-xs">
            {mcpHealth.map((srv) => {
              const cbColor =
                srv.circuit_state === "open"
                  ? "border-[var(--danger)]/50 text-[var(--danger)]"
                  : srv.circuit_state === "half_open"
                    ? "border-[var(--warn)]/50 text-[var(--warn)]"
                    : "border-[var(--ok)]/40 text-[var(--ok)]";
              return (
                <div
                  key={srv.name}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2"
                >
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono font-semibold text-[var(--text)]">{srv.name}</span>
                      <span className={`rounded-full border px-1.5 py-0.5 font-mono text-[10px] ${cbColor}`}>
                        {srv.circuit_state}
                      </span>
                      <span className="font-mono text-[11px] tabular-nums text-[var(--muted)]">
                        {srv.transport} | {srv.tools_count} tools
                        {srv.last_probe_ms != null ? ` | ${srv.last_probe_ms} ms` : ""}
                      </span>
                    </div>
                    <div className="truncate font-mono text-[11px] tabular-nums text-[var(--muted)]">
                      {srv.endpoint} | calls: {srv.total_calls} | errors: {srv.total_errors}
                      {srv.last_error ? ` | ${srv.last_error}` : ""}
                    </div>
                  </div>
                  {isAdmin && (srv.circuit_state !== "closed" || srv.total_errors > 0 || !srv.initialized) && (
                    <button
                      type="button"
                      disabled={mcpResetting === srv.name}
                      onClick={() => void handleResetMcp(srv.name)}
                      className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1 text-[11px] font-medium text-[var(--accent)] hover:border-[var(--accent)] disabled:opacity-50"
                    >
                      {ru ? "Сбросить" : "Reset"}
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        ) : (
          <div className="flex flex-wrap gap-1 font-mono text-[10px]">
            {(mcpConfigured.length > 0 ? mcpConfigured : mcpServers).map((srv) => {
              const active = mcpServers.includes(srv);
              return (
                <span
                  key={srv}
                  className={`rounded-full border px-2 py-0.5 ${
                    active
                      ? "border-[var(--ok)]/40 text-[var(--ok)]"
                      : "border-[var(--border)] text-[var(--muted)]"
                  }`}
                >
                  {srv} ({active ? "on" : "off"})
                </span>
              );
            })}
          </div>
        )}

        {isAdmin && mcpLogsOpen && (
          <div className="max-h-44 space-y-1 overflow-y-auto rounded-xl border border-[var(--border)] bg-[var(--surface)] p-2 font-mono text-[11px]">
            {mcpLogs.length === 0 ? (
              <div className="px-2 py-1 text-[var(--muted)]">
                {ru ? "Вызовов MCP пока не было" : "No MCP calls recorded yet"}
              </div>
            ) : (
              mcpLogs.map((entry, idx) => (
                <div
                  key={`${entry.ts}-${idx}`}
                  className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)]/60 py-1 last:border-b-0"
                >
                  <span className={entry.ok ? "text-[var(--text)]" : "text-[var(--danger)]"}>
                    {entry.server}.{entry.tool} [{entry.status}]
                  </span>
                  <span className="tabular-nums text-[var(--muted)]">{entry.latency_ms} ms</span>
                  {entry.error && (
                    <div className="w-full truncate text-[10px] text-[var(--danger)]">{entry.error}</div>
                  )}
                </div>
              ))
            )}
          </div>
        )}

        <div className="border-t border-[var(--border)] pt-2">
          <div className="mb-2 text-xs font-semibold text-[var(--text)]">
            {ru ? "Встроенные и MCP-инструменты" : "Tool Toggles"}
          </div>
          <div className="grid max-h-56 grid-cols-1 gap-1.5 overflow-y-auto pr-1 sm:grid-cols-2">
            {toolsList.map((tool) => {
              const disabled = prefs.disabledTools.includes(tool.name);
              return (
                <label
                  key={tool.name}
                  className="flex cursor-pointer items-center justify-between gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 text-xs"
                >
                  <div className="min-w-0">
                    <div className="truncate font-mono font-medium text-[var(--text)]">{tool.name}</div>
                    <div className="truncate text-[10px] text-[var(--muted)]">{tool.category} | {tool.source}</div>
                  </div>
                  <input
                    type="checkbox"
                    checked={!disabled}
                    onChange={() => toggleToolEnabled(tool.name)}
                    className="accent-[var(--accent)]"
                  />
                </label>
              );
            })}
          </div>
        </div>
      </div>

      {/* Imported Plugins & MCP Library Catalog (T-6.6) */}
      {plugins.length > 0 && (
        <div className="space-y-2.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
          <div className="flex items-center justify-between gap-2 text-xs font-semibold text-[var(--text)]">
            <span>{ru ? `Импортированные плагины (${plugins.length})` : `Imported Plugins (${plugins.length})`}</span>
          </div>
          <div className="grid max-h-56 grid-cols-1 gap-1.5 overflow-y-auto pr-1 sm:grid-cols-2">
            {plugins.map((pl) => (
              <div
                key={pl.id}
                className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <span className="truncate font-mono font-semibold text-[var(--text)]">{pl.id}</span>
                    <span className="rounded-full border border-[var(--border)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--muted)]">
                      {pl.skills_count} skills
                    </span>
                  </div>
                  <div className="truncate text-[10px] text-[var(--muted)]">{pl.description || pl.name}</div>
                </div>
                {isAdmin && (
                  <button
                    type="button"
                    disabled={pluginBusyId === pl.id}
                    onClick={async () => {
                      setPluginBusyId(pl.id);
                      try {
                        await api.togglePlugin(pl.id, !pl.enabled);
                        await loadToolsAndSkills();
                        toast.success(
                          ru
                            ? `Плагин ${pl.id} ${!pl.enabled ? "включён" : "выключен"}`
                            : `Plugin ${pl.id} ${!pl.enabled ? "enabled" : "disabled"}`,
                        );
                      } catch (e) {
                        toast.error(e instanceof Error ? e.message : String(e));
                      } finally {
                        setPluginBusyId("");
                      }
                    }}
                    className={`cursor-pointer rounded-lg border px-2 py-1 text-[11px] font-medium ${
                      pl.enabled
                        ? "border-[var(--ok)]/50 bg-[var(--ok)]/10 text-[var(--ok)]"
                        : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--muted)]"
                    }`}
                  >
                    {pl.enabled ? (ru ? "Вкл" : "On") : ru ? "Выкл" : "Off"}
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {mcpCatalog.length > 0 && (
        <div className="space-y-2.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
          <div className="text-xs font-semibold text-[var(--text)]">
            {ru ? `Библиотека MCP-коннекторов (${mcpCatalog.length})` : `MCP Connector Library (${mcpCatalog.length})`}
          </div>
          <div className="grid max-h-60 grid-cols-1 gap-1.5 overflow-y-auto pr-1 sm:grid-cols-2">
            {mcpCatalog.map((srv) => (
              <div
                key={srv.name}
                className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <span className="truncate font-mono font-semibold text-[var(--text)]">{srv.name}</span>
                    <span className="rounded border border-[var(--border)] px-1 py-0.5 font-mono text-[10px] text-[var(--muted)]">
                      {srv.transport}
                    </span>
                  </div>
                  <div className="truncate text-[10px] text-[var(--muted)]">
                    {srv.unsupported_platform ? `[${srv.unsupported_platform}] ` : ""}
                    {srv.purpose}
                  </div>
                </div>
                {isAdmin && (
                  <button
                    type="button"
                    disabled={mcpCatalogBusy === srv.name || Boolean(srv.unsupported_platform)}
                    onClick={async () => {
                      setMcpCatalogBusy(srv.name);
                      try {
                        await api.toggleMcpCatalog(srv.name, !srv.enabled);
                        await loadToolsAndSkills();
                        toast.success(
                          ru
                            ? `MCP ${srv.name} ${!srv.enabled ? "подключён" : "отключён"}`
                            : `MCP ${srv.name} ${!srv.enabled ? "enabled" : "disabled"}`,
                        );
                      } catch (e) {
                        toast.error(e instanceof Error ? e.message : String(e));
                      } finally {
                        setMcpCatalogBusy("");
                      }
                    }}
                    className={`cursor-pointer rounded-lg border px-2 py-1 text-[11px] font-medium disabled:opacity-40 ${
                      srv.enabled
                        ? "border-[var(--ok)]/50 bg-[var(--ok)]/10 text-[var(--ok)]"
                        : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--muted)]"
                    }`}
                  >
                    {srv.enabled ? (ru ? "Вкл" : "On") : ru ? "Выкл" : "Off"}
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Skills Manager (SKILL.md CRUD) */}
      <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-[var(--text)]">
            <Bot className="h-3.5 w-3.5 text-[var(--accent)]" />
            <span>
              {ru
                ? `Навыки агента (${skills.length} в workspace/skills)`
                : `Agent Skills (${skills.length} in workspace/skills)`}
            </span>
          </div>
          {skills.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <input
                aria-label={ru ? "Поиск навыка" : "Search skills"}
                value={skillQuery}
                onChange={(e) => setSkillQuery(e.target.value)}
                placeholder={ru ? "Поиск по навыкам..." : "Filter skills..."}
                className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs"
              />
              {plugins.length > 0 && (
                <select
                  aria-label={ru ? "Фильтр по плагину" : "Filter by plugin"}
                  value={skillPluginFilter}
                  onChange={(e) => setSkillPluginFilter(e.target.value)}
                  className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-xs"
                >
                  <option value="">{ru ? "Все плагины" : "All plugins"}</option>
                  {plugins.map((pl) => (
                    <option key={pl.id} value={pl.id}>
                      {pl.id} ({pl.skills_count})
                    </option>
                  ))}
                </select>
              )}
            </div>
          )}
        </div>

        {skills.length > 0 && (() => {
          const sq = skillQuery.trim().toLowerCase();
          const filteredSkills = skills.filter((sk) => {
            if (skillPluginFilter && (sk.plugin || "") !== skillPluginFilter) return false;
            if (!sq) return true;
            return (
              sk.name.toLowerCase().includes(sq) ||
              sk.description.toLowerCase().includes(sq) ||
              (sk.plugin || "").toLowerCase().includes(sq)
            );
          });
          const visibleSkills = showAllSkills ? filteredSkills : filteredSkills.slice(0, 40);
          return (
            <div className="space-y-1.5">
              {visibleSkills.map((sk) => (
                <div key={sk.name} className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-2.5 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => setExpandedSkill(expandedSkill === sk.name ? "" : sk.name)}
                      className="min-w-0 flex-1 cursor-pointer text-left"
                    >
                      <span className="font-mono font-semibold text-[var(--accent)]">{sk.name}</span>
                      {sk.plugin && (
                        <span className="ml-1.5 rounded border border-[var(--border)] px-1 py-0.5 font-mono text-[10px] text-[var(--muted)]">
                          {sk.plugin}
                        </span>
                      )}
                      <span className="ml-2 text-[var(--text-2)]">{sk.description}</span>
                    </button>
                    {sk.editable && isAdmin && (
                      <button
                        type="button"
                        aria-label={ru ? `Удалить навык ${sk.name}` : `Delete skill ${sk.name}`}
                        onClick={async () => {
                          if (typeof window !== "undefined" && !window.confirm(ru ? `Удалить навык «${sk.name}»?` : `Delete skill "${sk.name}"?`)) {
                            return;
                          }
                          try {
                            await api.deleteSkill(sk.slug || sk.name);
                            toast.success(ru ? `Навык ${sk.name} удалён` : "Skill deleted");
                            await loadToolsAndSkills();
                          } catch (e) {
                            toast.error(e instanceof Error ? e.message : String(e));
                          }
                        }}
                        className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:text-[var(--danger)]"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                  {expandedSkill === sk.name && (
                    <pre className="mt-2 max-h-36 overflow-auto rounded-lg bg-[var(--surface-2)] p-2 font-mono text-[11px] text-[var(--text-2)]">
                      {sk.body}
                    </pre>
                  )}
                </div>
              ))}
              {filteredSkills.length > 40 && (
                <button
                  type="button"
                  onClick={() => setShowAllSkills((v) => !v)}
                  className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-1 text-xs text-[var(--text-2)] hover:border-[var(--accent)]"
                >
                  {showAllSkills
                    ? ru ? "Свернуть список" : "Show fewer"
                    : ru ? `Показать все (${filteredSkills.length})` : `Show all (${filteredSkills.length})`}
                </button>
              )}
            </div>
          );
        })()}

        {isAdmin ? (
          <div className="grid grid-cols-1 gap-2 border-t border-[var(--border)] pt-3 sm:grid-cols-2">
            <input
              aria-label={ru ? "Slug навыка" : "Skill slug"}
              value={skillName}
              onChange={(e) => setSkillName(e.target.value)}
              placeholder={ru ? "Slug навыка (напр. 1c-audit)" : "Skill slug (e.g. 1c-audit)"}
              className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 font-mono text-xs"
            />
            <input
              aria-label={ru ? "Краткое описание навыка" : "Skill short description"}
              value={skillDesc}
              onChange={(e) => setSkillDesc(e.target.value)}
              placeholder={ru ? "Краткое описание (когда вызывать)" : "Short description"}
              className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs"
            />
            <textarea
              aria-label={ru ? "Инструкция навыка SKILL.md" : "Skill Markdown instructions"}
              rows={3}
              value={skillBody}
              onChange={(e) => setSkillBody(e.target.value)}
              placeholder={ru ? "Инструкция SKILL.md в Markdown..." : "Markdown instructions..."}
              className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-2.5 text-xs sm:col-span-2"
            />
            <div className="flex justify-end sm:col-span-2">
              <button
                type="button"
                disabled={!skillName.trim() || !skillBody.trim()}
                onClick={() => void handleSaveSkill()}
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[var(--accent)] px-3.5 py-1.5 text-xs font-medium text-[var(--on-accent)] disabled:opacity-45"
              >
                <Plus className="h-3.5 w-3.5" />
                <span>{ru ? "Добавить навык" : "Create Skill"}</span>
              </button>
            </div>
          </div>
        ) : (
          <div className="border-t border-[var(--border)] pt-2 text-xs text-[var(--muted)]">
            {ru
              ? "Глобальные навыки (SKILL.md) добавляет и редактирует администратор."
              : "Global workspace skills are managed by admins."}
          </div>
        )}
      </div>
    </div>
  );
}
