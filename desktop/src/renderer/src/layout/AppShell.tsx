import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react"

import logo from "../assets/logo-caigong-fde.svg"
import { BRAND_NAME, BRAND_SUBTITLE } from "../../../shared/brand"
import { useAuth } from "../auth/AuthProvider"
import { useConfirm } from "../common/ConfirmProvider"
import { AIServerChat } from "../ai/AIServerChat"
import { canLeaveDirtyWorkspace } from "../routing/navigationGuard"
import { routeHash, type AppRoute } from "../routing/useHashRoute"

const COLLAPSED_KEY = "fde.sidebar.collapsed"
const NARROW_SCREEN = "(max-width: 760px)"

export function AppShell({
  children,
  route,
}: {
  children: ReactNode
  route: AppRoute
}) {
  const { logout, user } = useAuth()
  const confirm = useConfirm()
  const isAdmin = user?.role === "admin"
  // 平台侧口径（goal-d8）：指标报表页对 admin/project_lead 开放
  const isPlatform = user?.role === "admin" || user?.role === "project_lead"
  // V3.2 模拟训练场：交付侧运营口径（fde_engineer 及以上；服务端同尺）
  const isDeliverySide =
    user?.role === "admin" || user?.role === "project_lead" || user?.role === "fde_engineer"
  const [collapsed, setCollapsed] = useState(() => readCollapsed())
  const [narrow, setNarrow] = useState(() => window.matchMedia?.(NARROW_SCREEN).matches ?? false)
  const [menuOpen, setMenuOpen] = useState(false)
  const menuToggle = useRef<HTMLButtonElement>(null)
  const nav = useRef<HTMLElement>(null)
  const workspace = useRef<HTMLElement>(null)
  const focusedTab = useRef<HTMLElement | null>(null)
  const [appVersion, setAppVersion] = useState("")

  // 路由边界按 hash 重新挂载。只有焦点所在的页签被替换时才恢复键盘焦点。
  useLayoutEffect(() => {
    const previous = focusedTab.current
    focusedTab.current = null
    if (!previous || previous.isConnected || document.activeElement !== document.body) return
    const current = workspace.current?.querySelector<HTMLElement>('.scrollable-tabs [aria-selected="true"]')
    if (current?.id === previous.id) current.focus({ preventScroll: true })
  }, [route])

  useEffect(() => {
    const query = window.matchMedia?.(NARROW_SCREEN)
    if (!query) return
    function resize(event: MediaQueryListEvent) {
      setNarrow(event.matches)
      setMenuOpen(false)
    }
    query.addEventListener("change", resize)
    return () => query.removeEventListener("change", resize)
  }, [])

  useEffect(() => {
    setMenuOpen(false)
  }, [route.kind])

  useEffect(() => {
    const container = nav.current
    const current = container?.querySelector('[aria-current="page"]')
    if (!container || !current || (narrow && !menuOpen)) return
    const bounds = container.getBoundingClientRect()
    const item = current.getBoundingClientRect()
    if (item.top < bounds.top || item.bottom > bounds.bottom) {
      container.scrollTop += item.top - bounds.top - (bounds.height - item.height) / 2
    }
  }, [route.kind, narrow, menuOpen, collapsed])

  useEffect(() => {
    let active = true
    void window.fde.app.version()
      .then((version) => { if (active) setAppVersion(version) })
      .catch(() => { /* Version text is supplementary and must not block the app. */ })
    return () => { active = false }
  }, [])

  function toggleCollapsed(): void {
    setCollapsed((current) => {
      const next = !current
      localStorage.setItem(COLLAPSED_KEY, next ? "collapsed" : "expanded")
      return next
    })
  }

  return (
    <div className={`app-shell${collapsed && !narrow ? " sidebar-collapsed" : ""}`}>
      <aside
        className={`sidebar${menuOpen ? " menu-open" : ""}`}
        onKeyDown={(event) => {
          if (menuOpen && event.key === "Escape") {
            setMenuOpen(false)
            menuToggle.current?.focus()
          }
        }}
        onClick={(event) => {
          if (menuOpen && (event.target as Element).closest("a")) setMenuOpen(false)
        }}
      >
        <div className="sidebar-top">
          <div className="brand-lockup">
            <img className="brand-logo" src={logo} alt={BRAND_NAME} />
            <div className="brand-text">
              <span className="brand-name">{BRAND_NAME}</span>
              <span className="brand-subtitle">{BRAND_SUBTITLE}</span>
            </div>
          </div>
          {narrow ? (
            <button type="button" className="sidebar-toggle" ref={menuToggle}
              aria-expanded={menuOpen} aria-controls="main-nav sidebar-account"
              onClick={() => setMenuOpen(!menuOpen)}>
              <svg {...iconProps}><path d={menuOpen ? "M5 5l14 14M19 5 5 19" : "M3 5h18M3 12h18M3 19h18"} /></svg>
              {menuOpen ? "收起菜单" : "菜单"}
            </button>
          ) : null}
        </div>
        <nav aria-label="主导航" id="main-nav" ref={nav}>
          <div className="nav-group">
            <p className="nav-group-title">工作区</p>
            <NavLink route={route} target={{ kind: "projects" }} label="项目工作台" icon={<GridIcon />} />
            <NavLink route={route} target={{ kind: "bridge" }} label="集成桥" icon={<BridgeIcon />} />
            <NavLink route={route} target={{ kind: "task-center" }} label="任务中心" icon={<TaskIcon />} />
            <NavLink route={route} target={{ kind: "translator" }} label="翻译器" icon={<svg {...iconProps}><path d="M2 5h12M8 2v3M5 8q2 5 7 7M11 5q0 7-8 12M13 21l4-11 4 11m-6-4h4" /></svg>} />
          </div>
          <div className="nav-group">
            <p className="nav-group-title">交付与商业</p>
            <NavLink route={route} target={{ kind: "dispatch" }} label="派单池" icon={<svg {...iconProps}><path d="m3 10 18-7-7 18-3-8-8-3Zm8 3L21 3" /></svg>} />
            <NavLink route={route} target={{ kind: "leads" }} label="线索池" icon={<FunnelIcon />} />
            <NavLink route={route} target={{ kind: "enterprise-space" }} label="企业空间" icon={<svg {...iconProps}><path d="M2 21h20M4 21V3h10v18m0-12h6v12M8 7h2m-2 4h2m-2 4h2" /></svg>} />
            <NavLink route={route} target={{ kind: "partner-operations" }} label="伙伴运营" icon={<svg {...iconProps}><circle cx="12" cy="5" r="3" /><circle cx="5" cy="18" r="3" /><circle cx="19" cy="18" r="3" /><path d="m4 13 4-6m8 0 4 6M10 19h4" /></svg>} />
            {isDeliverySide ? (
              <NavLink route={route} target={{ kind: "simulation" }} label="模拟训练场" icon={<BoxesIcon />} />
            ) : null}
            {isDeliverySide ? (
              <NavLink route={route} target={{ kind: "mentor-queue" }} label="导师队列" icon={<svg {...iconProps}><path d="m2 8 10-5 10 5-10 5L2 8Zm4 2v7q6 5 12 0v-7m4-2v8" /></svg>} />
            ) : null}
            {isPlatform ? (
              <NavLink route={route} target={{ kind: "metrics" }} label="指标报表" icon={<svg {...iconProps}><path d="M3 3v18h18M8 16v-4m5 4V5m5 11V9" /></svg>} />
            ) : null}
            {isAdmin ? (
              <NavLink route={route} target={{ kind: "pilot" }} label="试点报告" icon={<svg {...iconProps}><path d="M4 22V3h9l1 3h7l-3 5 3 5h-8l-1-3H4" /></svg>} />
            ) : null}
          </div>
          <div className="nav-group">
            <p className="nav-group-title">资源</p>
            <NavLink route={route} target={{ kind: "extensions" }} label="AI 与扩展" icon={<ExtensionIcon />} />
            <NavLink route={route} target={{ kind: "help" }} label="使用帮助" icon={<HelpIcon />} />
            {isAdmin ? <>
              <NavLink route={route} target={{ kind: "templates" }} label="行业模板" icon={<LayersIcon />} />
              <NavLink route={route} target={{ kind: "document-templates" }} label="文档模板" icon={<DocumentIcon />} />
            </> : null}
          </div>
          {isAdmin ? (
            <div className="nav-group">
              <p className="nav-group-title">管理</p>
              <NavLink route={route} target={{ kind: "modules" }} label="模块管理" icon={<svg {...iconProps}><path d="M9 3h6v6H9zM2 15h7v6H2zm13 0h7v6h-7zM12 9v3m-7 3v-3h14v3" /></svg>} />
              <NavLink route={route} target={{ kind: "users" }} label="用户管理" icon={<PeopleIcon />} />
              <NavLink route={route} target={{ kind: "system-configuration" }} label="系统配置" icon={<SettingsIcon />} />
              <NavLink route={route} target={{ kind: "commercial-ops" }} label="商业化运维" icon={<GaugeIcon />} />
            </div>
          ) : null}
        </nav>
        <div className="sidebar-bottom">
          <button
            className="sidebar-toggle"
            type="button"
            aria-label={collapsed ? "展开侧边栏" : "收起侧边栏"}
            aria-expanded={!collapsed}
            title={collapsed ? "展开侧边栏" : "收起侧边栏"}
            onClick={toggleCollapsed}
          >
            <CollapseIcon />
          </button>
          {/* 账号区两行式（2026-11-09 蔡工反馈四行占高不协调）：上行=显示名+角色
              同一基线；下行=版本 | 退出登录 分居两端。全部信息保留，高度减半。 */}
          <div className="sidebar-account" id="sidebar-account">
            <div className="account-identity">
              <a className="account-name account-link" href={routeHash({ kind: "account" })}>{user?.displayName}</a>
              <small className="account-role">{roleLabel(user?.role)}</small>
            </div>
            <div className="account-foot">
              {appVersion ? <small className="app-version">v{appVersion}</small> : null}
              <button className="text-button" type="button" onClick={() => {
                if (!canLeaveDirtyWorkspace("logout")) return
                void confirm({
                  title: "退出登录",
                  description: "确定退出当前账号吗？",
                  confirmLabel: "退出登录",
                }).then((accepted) => { if (accepted) void logout() })
              }}>
                退出登录
              </button>
            </div>
          </div>
        </div>
      </aside>
      <main className="workspace" ref={workspace} onFocusCapture={(event) => {
        focusedTab.current = event.target.closest<HTMLElement>('.scrollable-tabs [role="tab"]')
      }}>{children}</main>
      <AIServerChat route={route} />
    </div>
  )
}

function NavLink({
  route,
  target,
  label,
  icon,
}: {
  route: AppRoute
  target: AppRoute
  label: string
  icon: ReactNode
}) {
  const current = route.kind === target.kind || (
    target.kind === "projects" && (route.kind === "new-project" || route.kind === "project")
  )
  return (
    <a
      className={`nav-item${current ? " active" : ""}`}
      href={routeHash(target)}
      aria-current={current ? "page" : undefined}
      aria-label={label}
      title={label}
    >
      <span className="nav-icon" aria-hidden="true">{icon}</span>
      <span className="nav-label">{label}</span>
    </a>
  )
}

const iconProps = {
  width: 20,
  height: 20,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 2,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
  "aria-hidden": true,
}

function GridIcon() {
  return (
    <svg {...iconProps}>
      <rect x="3" y="3" width="7" height="7" rx="1.5" />
      <rect x="14" y="3" width="7" height="7" rx="1.5" />
      <rect x="3" y="14" width="7" height="7" rx="1.5" />
      <rect x="14" y="14" width="7" height="7" rx="1.5" />
    </svg>
  )
}

function BridgeIcon() {
  return (
    <svg {...iconProps}>
      <path d="M2 12h4M18 12h4" />
      <rect x="6" y="7" width="12" height="10" rx="2" />
      <path d="M10 12h4" />
    </svg>
  )
}

function LayersIcon() {
  return (
    <svg {...iconProps}>
      <path d="m12 2 10 5-10 5L2 7l10-5z" />
      <path d="m2 12 10 5 10-5" />
      <path d="m2 17 10 5 10-5" />
    </svg>
  )
}

function BoxesIcon() {
  return (
    <svg {...iconProps}>
      <path d="M12 3 3.5 7.5v9L12 21l8.5-4.5v-9L12 3z" />
      <path d="M3.5 7.5 12 12l8.5-4.5" />
      <path d="M12 12v9" />
    </svg>
  )
}

function DocumentIcon() {
  return (
    <svg {...iconProps}>
      <path d="M6 2h8l4 4v16H6z" />
      <path d="M14 2v5h5M9 12h6M9 16h6" />
    </svg>
  )
}

function CollapseIcon() {
  return (
    <svg {...iconProps}>
      <path d="m15 18-6-6 6-6" />
    </svg>
  )
}

function PeopleIcon() {
  return (
    <svg {...iconProps}>
      <circle cx="9" cy="8" r="3.5" />
      <path d="M2.5 20c0-3.1 3-5 6.5-5s6.5 1.9 6.5 5" />
      <circle cx="17" cy="9" r="2.75" />
      <path d="M15.25 15.4c2.9.6 5.25 2.4 5.25 4.6" />
    </svg>
  )
}

function HelpIcon() {
  return (
    <svg {...iconProps}>
      <circle cx="12" cy="12" r="9" />
      <path d="M9.5 9a2.5 2.5 0 0 1 5 .5c0 1.7-2.5 2-2.5 3.5" />
      <path d="M12 17h.01" />
    </svg>
  )
}

function TaskIcon() {
  return (
    <svg {...iconProps}>
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <path d="m7 9 2 2 4-4M14 10h4M7 15h11" />
    </svg>
  )
}

function FunnelIcon() {
  return (
    <svg {...iconProps}>
      <path d="M3 4h18l-7 8v6l-4 2v-8L3 4z" />
    </svg>
  )
}

function ExtensionIcon() {
  return (
    <svg {...iconProps}>
      <path d="M12 3v4M12 17v4M3 12h4M17 12h4" />
      <circle cx="12" cy="12" r="5" />
      <path d="m5.6 5.6 2.8 2.8M15.6 15.6l2.8 2.8M18.4 5.6l-2.8 2.8M8.4 15.6l-2.8 2.8" />
    </svg>
  )
}


function GaugeIcon() {
  return (
    <svg {...iconProps}>
      <path d="M12 14a2 2 0 1 0 0-4 2 2 0 0 0 0 4z" />
      <path d="m13.4 10.6 3.2-3.2" />
      <path d="M4.2 18a9 9 0 1 1 15.6 0" />
    </svg>
  )
}

function SettingsIcon() {
  return (
    <svg {...iconProps}>
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-2.8 2.8-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.6v.2h-4V21a1.7 1.7 0 0 0-1-1.6 1.7 1.7 0 0 0-1.9.3l-.1.1L4.2 17l.1-.1a1.7 1.7 0 0 0 .3-1.9A1.7 1.7 0 0 0 3 14H2.8v-4H3a1.7 1.7 0 0 0 1.6-1 1.7 1.7 0 0 0-.3-1.9L4.2 7 7 4.2l.1.1a1.7 1.7 0 0 0 1.9.3A1.7 1.7 0 0 0 10 3V2.8h4V3a1.7 1.7 0 0 0 1 1.6 1.7 1.7 0 0 0 1.9-.3l.1-.1L19.8 7l-.1.1a1.7 1.7 0 0 0-.3 1.9 1.7 1.7 0 0 0 1.6 1h.2v4H21a1.7 1.7 0 0 0-1.6 1z" />
    </svg>
  )
}

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(COLLAPSED_KEY) === "collapsed"
  } catch {
    return false
  }
}

function roleLabel(role: string | undefined): string {
  return {
    admin: "管理员",
    fde_engineer: "工程师",
    project_lead: "项目负责人",
    viewer: "查看者",
  }[role ?? ""] ?? "企业用户"
}
