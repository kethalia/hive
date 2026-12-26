"use client";

import { useQueries, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRuntimeConfig } from "@/components/runtime-config-provider";
import type {
  CommandPaletteAction,
  CommandPalettePage,
} from "@/components/terminal/CommandPalette";
import type { WorkspaceOperationState } from "@/components/workspaces/WorkspaceDetails";
import { useProjectsPalette } from "@/hooks/useProjectsPalette";
import { useWindowCreationPages } from "@/hooks/useWindowCreationPages";
import type { CoderWorkspace } from "@/lib/coder/types";
import { discoveryOptions } from "@/lib/discovery/queries";
import { isDiscoveryDenied } from "@/lib/discovery/types";
import { isCloneTerminalSessionName } from "@/lib/git/clone-terminal-session";
import { workspaceTemplateCapabilities } from "@/lib/templates/catalog";
import { matchesProjectSearch } from "@/lib/terminal/command-search";
import { registerGlobalCommandPaletteSource } from "@/lib/terminal/global-command-palette";
import type { GeneralPane, ProjectTerminalRequest } from "@/lib/workspaces/general-workspace";
import { repositories, repositoryTerminalPane } from "@/lib/workspaces/terminal-selection";

export function useGeneralWorkspaceCommands({
  workspaces,
  onOpenPane,
  onError,
  onStart,
  onStop,
  onStartForProjects,
  onOpenProject,
  operations,
  initialWorkspaceId,
  additionalActions,
}: {
  workspaces: CoderWorkspace[];
  onOpenPane: (pane: GeneralPane) => void;
  onError: (message: string) => void;
  onStart: (workspaceId: string) => Promise<void>;
  onStop: (workspaceId: string) => Promise<void>;
  onOpenProject?: (project: ProjectTerminalRequest) => void;
  onStartForProjects?: (workspaceId: string) => Promise<void>;
  operations?: Record<string, WorkspaceOperationState>;
  initialWorkspaceId?: string;
  additionalActions?: CommandPaletteAction[];
}) {
  const client = useQueryClient();
  const { projectDiscoveryEnabled } = useRuntimeConfig();
  const checkoutGroup = projectDiscoveryEnabled ? "Checkouts" : "Projects";
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const projects = useProjectsPalette({
    enabled: !!projectDiscoveryEnabled && !!onOpenProject,
    open,
    query,
    workspaces,
    initialWorkspaceId,
    operations,
    onStart: onStartForProjects ?? onStart,
    onOpenProject: (project) => onOpenProject?.(project),
  });
  const { pages: creationPages, beginCreation } = useWindowCreationPages({
    workspaces,
    initialWorkspaceId,
    open,
    onOpenPane,
  });
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  // Polling returns new workspace objects. Rediscover only when the running builds change or search opens.
  const targets = JSON.stringify(
    workspaces
      .filter((w) => w.latest_build.status === "running")
      .map((w) => [w.id, w.latest_build.id])
      .sort(),
  );
  const selected = useMemo(
    () =>
      (JSON.parse(targets) as [string, string][]).map(([workspaceId, buildId]) => ({
        workspaceId,
        buildId,
      })),
    [targets],
  );
  const sessions = useQueries({
    queries: selected.map((target) => ({
      ...discoveryOptions("sessions", target),
      enabled: open,
      refetchInterval: open ? 5_000 : (false as const),
    })),
    combine: (results) => results.map(({ data, error, isPending }) => ({ data, error, isPending })),
  });
  const clones = useQueries({
    queries: selected.map((target) => ({
      ...discoveryOptions("repositories", target),
      enabled: open,
      refetchInterval: open ? 60_000 : (false as const),
    })),
    combine: (results) => results.map(({ data, error, isPending }) => ({ data, error, isPending })),
  });
  const loading = open && [...sessions, ...clones].some((result) => result.isPending);
  const data = useMemo(
    () =>
      selected.map((target, index) => {
        const denied = [sessions[index].error, clones[index].error].some(isDiscoveryDenied);
        return {
          workspaceId: target.workspaceId,
          sessions: denied
            ? []
            : (sessions[index].data ?? [])
                .map((session) => session.name)
                .filter((name) => !isCloneTerminalSessionName(name)),
          repositories: denied ? [] : repositories(clones[index].data?.nodes ?? []),
          error:
            sessions[index].error || clones[index].error
              ? "Could not refresh some results. Previously loaded results are still shown. Retry to update them."
              : undefined,
        };
      }),
    [selected, sessions, clones],
  );

  const retryWorkspace = useCallback(
    (workspaceId: string) => {
      const target = selected.find((item) => item.workspaceId === workspaceId);
      if (!target) return;
      for (const resource of ["sessions", "repositories"] as const) {
        void client
          .fetchQuery({
            ...discoveryOptions(resource, target, true),
            staleTime: 0,
          })
          .catch(() => {});
      }
    },
    [client, selected],
  );

  const run = useCallback(
    async (operation: () => Promise<GeneralPane>) => {
      if (pending.current) return;
      pending.current = true;
      setBusy(true);
      try {
        onOpenPane(await operation());
      } catch (error) {
        onError(error instanceof Error ? error.message : "Could not open terminal.");
      } finally {
        pending.current = false;
        setBusy(false);
      }
    },
    [onOpenPane, onError],
  );

  const workspacePages = useMemo(() => {
    const pages: Record<string, CommandPalettePage> = {};
    for (const workspace of workspaces) {
      const status = workspace.latest_build.status;
      const actions: CommandPaletteAction[] = [
        {
          id: `open-workspace:${workspace.id}`,
          label: "Open workspace window",
          group: "Workspace",
          description: "Status, actions and build logs",
          icon: "desktop",
          onSelect: () =>
            onOpenPane({
              kind: "hive",
              tool: "workspace-details",
              workspaceId: workspace.id,
              label: workspace.name,
            }),
        },
      ];
      if (status === "running" || status === "stopped") {
        const start = status === "stopped";
        actions.push({
          id: `lifecycle:${workspace.id}`,
          label: start ? "Start workspace" : "Stop workspace",
          group: "Workspace",
          onSelect: () => {
            void (start ? onStart : onStop)(workspace.id).catch((error) => onError(error.message));
          },
        });
      }
      pages[`workspace:${workspace.id}`] = { title: workspace.name, actions };
    }
    return pages;
  }, [workspaces, onOpenPane, onStart, onStop, onError]);

  const actions = useMemo<CommandPaletteAction[]>(() => {
    const resultsByWorkspace = workspaces.flatMap<CommandPaletteAction>((workspace) => {
      const status = workspace.latest_build.status;
      const capabilities = workspaceTemplateCapabilities(
        workspace.template_name ?? "",
        workspace.latest_build.has_owner_desktop,
      );
      const apps = [
        {
          tool: "files",
          label: "Files",
          aliases: ["file browser", "file manager"],
          available: capabilities.fileBrowser,
        },
        {
          tool: "code",
          label: "VS Code",
          aliases: ["vscode", "editor", "code editor"],
          available: capabilities.editor,
        },
        {
          tool: "desktop",
          label: "Desktop",
          aliases: ["remote desktop"],
          available: capabilities.desktop,
        },
      ] as const;
      const details: CommandPaletteAction = {
        id: `workspace:${workspace.id}`,
        label: workspace.name,
        group: "Workspaces",
        description: status,
        icon: "desktop",
        rightLabel: "Actions",
        onSelect: () => ({ page: `workspace:${workspace.id}` }),
      };
      if (status !== "running") {
        if (status !== "stopped") return [details];
        const availableApps = apps.filter((app) => app.available);
        const available = availableApps.map((app) => app.label);

        return [
          details,
          {
            id: `start-workspace:${workspace.id}`,
            label: `Start ${workspace.name}`,
            description: `${status} · Terminals, repositories${available.length ? `, ${available.join(", ")}` : ""}`,
            group: "Workspaces",
            aliases: availableApps.flatMap<string>((app) => app.aliases),
            value: `${workspace.name} ${status} start workspace terminals repositories agents ${available.join(" ")}`,
            rightLabel: status,
            icon: "terminal",
            disabled: busy,
            onSelect: () => {
              void onStart(workspace.id).catch((error) => onError(error.message));
            },
          },
        ];
      }
      const found = data.find((entry) => entry.workspaceId === workspace.id);
      const results: CommandPaletteAction[] = [details];
      for (const repository of found?.repositories ?? []) {
        if (matchesProjectSearch(repository.label, repository.relativePath, query))
          results.push({
            id: `repository:${workspace.id}:${repository.cloneSessionKey}`,
            label: repository.label,
            description: `${workspace.name} · ${repository.relativePath}`,
            group: checkoutGroup,
            value: `${repository.label} ${repository.relativePath} ${workspace.name}`,
            rightLabel: "Open terminal",
            icon: "terminal",
            disabled: busy,
            onSelect: () => {
              void run(() => repositoryTerminalPane(workspace.id, repository));
            },
          });
        for (const app of apps) {
          if (!app.available || app.tool === "desktop") continue;
          results.push({
            id: `project-app:${workspace.id}:${app.tool}:${repository.cloneSessionKey}`,
            label: `${app.label} · ${repository.label}`,
            description: `${workspace.name} · ${repository.relativePath}`,
            group: app.label,
            value: `${app.label} ${repository.label} ${repository.relativePath} ${workspace.name}`,
            icon: app.tool,
            disabled: busy,
            onSelect: () =>
              onOpenPane({
                kind: "app",
                workspaceId: workspace.id,
                tool: app.tool,
                projectPath: repository.relativePath,
                label: `${app.label} · ${repository.label}`,
              }),
          });
        }
        results.push({
          id: `project-logs:${workspace.id}:${repository.cloneSessionKey}`,
          label: `Logs · ${repository.label}`,
          description: `${workspace.name} · ${repository.relativePath}`,
          group: "Logs",
          value: `logs events ${repository.label} ${repository.relativePath} ${workspace.name}`,
          icon: "search",
          disabled: busy,
          onSelect: () => {
            void run(async () => {
              const terminal = await repositoryTerminalPane(workspace.id, repository);
              if (terminal.kind !== "terminal") throw new Error("Project terminal is unavailable.");
              return {
                kind: "hive",
                tool: "logs",
                label: "Logs",
                workspaceId: workspace.id,
                sessionName: terminal.sessionName,
              };
            });
          },
        });
      }
      for (const sessionName of found?.sessions ?? []) {
        results.push({
          id: `session:${workspace.id}:${sessionName}`,
          label: sessionName,
          description: workspace.name,
          group: "Terminals",
          value: `${sessionName} ${workspace.name}`,
          rightLabel: "Open",
          icon: "terminal",
          disabled: busy,
          onSelect: () =>
            onOpenPane({
              kind: "terminal",
              workspaceId: workspace.id,
              sessionName,
              label: sessionName,
            }),
        });
      }
      for (const app of apps) {
        if (!app.available) continue;
        results.push({
          id: `app:${workspace.id}:${app.tool}`,
          label: app.label,
          aliases: app.aliases,
          description: workspace.name,
          group: app.label === "Desktop" ? "Desktops" : app.label,
          value: `${app.label} ${workspace.name} ${app.tool} app`,
          icon: app.tool,
          disabled: busy,
          onSelect: () =>
            onOpenPane({
              kind: "app",
              workspaceId: workspace.id,
              tool: app.tool,
              label: app.label,
            }),
        });
      }
      if (found?.error)
        results.push({
          id: `retry-terminals:${workspace.id}`,
          label: `Retry terminals in ${workspace.name}`,
          description: found.error,
          group: "Terminals",
          value: `retry terminals repositories ${workspace.name}`,
          icon: "search",
          closeOnSelect: false,
          onSelect: () => {
            retryWorkspace(workspace.id);
          },
        });
      return results;
    });
    return [
      {
        id: "new-terminal",
        label: "Create terminal",
        aliases: ["new terminal", "create terminal", "create session", "shell"],
        description: "Open a named terminal session",
        group: "Terminals",
        value: "new session terminal",
        icon: "plus",
        disabled: busy,
        onSelect: () => beginCreation("terminal"),
      },
      ...resultsByWorkspace.filter((action) => action.group === "Terminals"),
      {
        id: "new-project",
        label: projectDiscoveryEnabled ? "Clone repository" : "New project",
        aliases: ["clone repository", "new repository", "create project", "clone"],
        description: "Clone a GitHub organization/repository",
        group: checkoutGroup,
        value: "new project clone github repository",
        icon: "plus",
        disabled: busy,
        onSelect: () => beginCreation("project"),
      },
      ...resultsByWorkspace.filter((action) => action.group === checkoutGroup),
      ...resultsByWorkspace.filter(
        (action) => action.group !== "Terminals" && action.group !== checkoutGroup,
      ),
    ];
  }, [
    data,
    query,
    workspaces,
    busy,
    run,
    onOpenPane,
    onStart,
    onError,
    retryWorkspace,
    beginCreation,
    checkoutGroup,
    projectDiscoveryEnabled,
  ]);

  useEffect(
    () =>
      registerGlobalCommandPaletteSource({
        id: "general-workspace",
        handlesWorkspaces: true,
        pages: { ...creationPages, ...workspacePages, ...projects.pages },
        actions: [
          ...(projects.browse ? [projects.browse] : []),
          ...actions,
          ...(additionalActions ?? []),
        ],
        searchValue: query,
        onSearchValueChange: setQuery,
        onOpenChange: setOpen,
        searchPlaceholder: "Search Hive…",
        emptyText: "No matching windows or commands.",
        loadingText: loading ? "Loading terminals and repositories…" : undefined,
      }),
    [actions, query, loading, additionalActions, creationPages, workspacePages, projects],
  );
}
