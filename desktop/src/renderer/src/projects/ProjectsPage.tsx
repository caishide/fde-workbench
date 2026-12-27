import { useEffect, useMemo, useRef, useState } from "react"

import { ApiClientError } from "../api/client"
import { useAuth } from "../auth/AuthProvider"
import { fetchAllPages, requirePage } from "../workbench/fetchAllPages"
import { isProjectDto } from "../workbench/runtimeValidation"
import type { PageDto, ProjectDto, ProjectStatus } from "../workbench/types"
import { Loading } from "../components/ui"
import {
  emptyProjectFilters,
  ProjectFilters,
  type ProjectFilterOptions,
  type ProjectFilterValues,
} from "./ProjectFilters"

const PAGE_SIZE = 20
const FACET_PAGE_SIZE = 100
const emptyFilterOptions: ProjectFilterOptions = { leaders: [], industries: [], modules: [] }
const VIEW_KEY = "fde.projects.view"
type ProjectView = "list" | "cards"

export function ProjectsPage() {
  const { apiRequest, user } = useAuth()
  const [draftFilters, setDraftFilters] = useState<ProjectFilterValues>(emptyProjectFilters)
  const [appliedFilters, setAppliedFilters] = useState<ProjectFilterValues>(emptyProjectFilters)
  const [page, setPage] = useState(1)
  const [result, setResult] = useState<PageDto<ProjectDto> | null>(null)
  const [options, setOptions] = useState<ProjectFilterOptions>(emptyFilterOptions)
  const [loading, setLoading] = useState(true)
  const [facetsLoading, setFacetsLoading] = useState(true)
  const [error, setError] = useState("")
  const [facetError, setFacetError] = useState("")
  const [listRetry, setListRetry] = useState(0)
  const [facetRetry, setFacetRetry] = useState(0)
  const [view, setView] = useState<ProjectView>(() => {
    try {
      return localStorage.getItem(VIEW_KEY) === "cards" ? "cards" : "list"
    } catch {
      return "list"
    }
  })
  const listTitle = useRef<HTMLHeadingElement>(null)
  const requestSequence = useRef(0)
  const facetSequence = useRef(0)
  const path = useMemo(() => projectListPath(appliedFilters, page), [appliedFilters, page])

  useEffect(() => {
    let active = true
    const sequence = ++requestSequence.current
    setLoading(true)
    setError("")
    void apiRequest<unknown>(path, { method: "GET" })
      .then((next) => {
        if (!active || sequence !== requestSequence.current) return
        setResult(requirePage(next, page, PAGE_SIZE, isProjectDto))
      })
      .catch((caught) => {
        if (!active || sequence !== requestSequence.current) return
        setError(projectListError(caught))
      })
      .finally(() => {
        if (active && sequence === requestSequence.current) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [apiRequest, path, user?.id, listRetry])

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    const sequence = ++facetSequence.current
    setFacetsLoading(true)
    setFacetError("")
    setOptions(emptyFilterOptions)
    void fetchAllPages({
      apiRequest,
      pathForPage: (facetPage, pageSize) => `/api/v1/projects?page=${facetPage}&page_size=${pageSize}`,
      itemKey: (project: ProjectDto) => project.id,
      validateItem: isProjectDto,
      signal: controller.signal,
      pageSize: FACET_PAGE_SIZE,
    })
      .then((projects) => {
        if (!active || sequence !== facetSequence.current) return
        setOptions(filterOptionsFrom(projects))
      })
      .catch((caught) => {
        if (!active || sequence !== facetSequence.current || isAbortError(caught)) return
        setOptions(emptyFilterOptions)
        setFacetError(facetLoadError(caught))
      })
      .finally(() => {
        if (active && sequence === facetSequence.current) setFacetsLoading(false)
      })
    return () => {
      active = false
      controller.abort()
    }
  }, [apiRequest, user?.id, facetRetry])

  const pageCount = Math.max(1, Math.ceil((result?.total ?? 0) / PAGE_SIZE))
  const canCreate = user?.role === "admin" || user?.role === "project_lead"
  const filters = [
    appliedFilters.search && `“${appliedFilters.search}”`,
    appliedFilters.status && projectStatusLabel(appliedFilters.status),
    options.leaders.find((leader) => leader.id === appliedFilters.leaderUserId)?.display_name,
    appliedFilters.industry,
    options.modules.find((module) => module.key === appliedFilters.moduleKey)?.name,
  ].filter(Boolean)

  function applyFilters(next: ProjectFilterValues): void {
    const normalized = normalizeFilters(next)
    setPage(1)
    setDraftFilters(normalized)
    setAppliedFilters(normalized)
    if (error) setListRetry((n) => n + 1)
  }

  function changePage(next: number): void {
    setPage(next)
    listTitle.current?.focus({ preventScroll: true })
    listTitle.current?.scrollIntoView?.({ block: "start" })
  }

  function changeView(next: ProjectView): void {
    setView(next)
    try {
      localStorage.setItem(VIEW_KEY, next)
    } catch {
      // Storage can be blocked in the web client. Keep the current view in memory.
    }
  }

  return (
    <div id="projects" className="page-stack">
      <header className="page-header projects-header">
        <h1>项目工作台</h1>
        {canCreate ? (
          <a className="primary-button button-link" href="#projects/new">
            <svg width="16" height="16" viewBox="0 0 16 16" stroke="currentColor" strokeWidth="1.75" aria-hidden="true"><path d="M8 1v14M1 8h14" /></svg>
            新建项目
          </a>
        ) : null}
      </header>

      <ProjectFilters
        value={draftFilters}
        options={options}
        facetsDisabled={facetsLoading || !!facetError}
        canReset={filters.length > 0 || Object.values(draftFilters).some(Boolean)}
        onChange={setDraftFilters}
        onApply={() => applyFilters(draftFilters)}
        onReset={() => applyFilters(emptyProjectFilters)}
      />

      {facetsLoading ? <p className="muted" role="status">正在加载负责人、行业和模块，已可搜索项目或按状态筛选。</p> : null}
      {facetError ? (
        <div className="form-error banner project-feedback" role="alert">
          {facetError} 仍可搜索项目或按状态筛选。
          <button type="button" className="secondary-button compact" onClick={() => setFacetRetry((n) => n + 1)}>重试筛选项</button>
        </div>
      ) : null}

      <section className="project-results" aria-labelledby="project-list-title">
        <div className="project-toolbar">
          <h2 id="project-list-title" ref={listTitle} tabIndex={-1}>项目列表</h2>
          <span role="status">{!loading && !error && result ? `${result.total} 个项目` : null}</span>
          <div className="project-view" role="group" aria-label="项目视图">
            <button type="button" aria-pressed={view === "list"} onClick={() => changeView("list")}>
              <svg width="16" height="16" viewBox="0 0 16 16" stroke="currentColor" strokeWidth="1.6" aria-hidden="true"><path d="M1 3h2m2 0h10M1 8h2m2 0h10M1 13h2m2 0h10" /></svg>
              列表
            </button>
            <button type="button" aria-pressed={view === "cards"} onClick={() => changeView("cards")}>
              <svg width="16" height="16" viewBox="0 0 16 16" stroke="currentColor" strokeWidth="1.5" fill="none" aria-hidden="true"><path d="M1 1h5v5H1zM10 1h5v5h-5zM1 10h5v5H1zM10 10h5v5h-5z" /></svg>
              卡片
            </button>
          </div>
        </div>
        {filters.length > 0 ? <p className="project-applied">已筛选　{filters.join(" · ")}</p> : null}
        {loading ? <Loading label="正在加载项目…" /> : error ? (
          <div className="form-error project-feedback" role="alert">
            {error}
            <button type="button" className="secondary-button" onClick={() => setListRetry((n) => n + 1)}>重试加载项目</button>
          </div>
        ) : !result || result.items.length === 0 ? (
          <div className="empty-state">
            <p>暂无符合条件的项目。</p>
            {filters.length ? (
              <button type="button" className="secondary-button" onClick={() => applyFilters(emptyProjectFilters)}>清除筛选并查看全部</button>
            ) : canCreate ? "点击「新建项目」开始创建。" : "请联系项目负责人确认项目成员权限。"}
          </div>
        ) : (
          <div className={view === "list" ? "project-rows" : "project-list-grid"}>
            {view === "list" ? (
              <div className="project-columns" aria-hidden="true">
                <span>项目 / 编号</span><span>企业代号 / 行业</span><span>负责人</span>
                <span>状态</span><span>完成度</span><span>计划起止</span><span>操作</span>
              </div>
            ) : null}
            {result.items.map((project) => (
              <article className="project-card" aria-labelledby={`project-card-${project.id}`} key={project.id}>
                <div className="project-card-title">
                  <h3 id={`project-card-${project.id}`}>{project.name}</h3>
                  <span className="project-card-code">{project.project_code}</span>
                </div>
                <div className="project-company">
                  <span>{project.enterprise_code}</span>
                  <span className="project-industry">{project.industry}</span>
                </div>
                <div className="project-owner"><span className="project-card-label">负责人 </span><span>{project.leader.display_name}</span></div>
                <span className={`project-state badge ${projectStatusClass(project.status)}`}>{projectStatusLabel(project.status)}</span>
                <div className="project-card-modules">
                  {project.modules.length === 0 ? <span>暂无模块</span> : project.modules.map((module) => (
                    <span className="chip" key={module.id}>{module.name}</span>
                  ))}
                </div>
                <div className="project-card-progress">
                  <span className="project-card-label">完成度</span>
                  <strong>{project.completion}%</strong>
                  <progress className="completion-meter" max="100" value={project.completion} aria-label={`${project.name} 完成度 ${project.completion}%`} />
                </div>
                <div className="project-card-date">
                  <span>{project.planned_start_date}</span>
                  <span>至 {project.planned_end_date ?? "待排期"}</span>
                </div>
                <a className="project-enter" aria-label={`进入项目：${project.name}`} href={`#projects/${encodeURIComponent(project.id)}`}>
                  进入项目
                  <svg width="16" height="16" viewBox="0 0 16 16" stroke="currentColor" strokeWidth="1.5" fill="none" aria-hidden="true"><path d="M2 8h12m-5-5 5 5-5 5" /></svg>
                </a>
              </article>
            ))}
          </div>
        )}
        {!loading && !error && result && (pageCount > 1 || page > 1) ? (
          <div className="pagination" aria-label="项目分页">
            <button className="secondary-button compact" type="button" disabled={page <= 1} onClick={() => changePage(page - 1)}>上一页</button>
            <span>第 {page} / {pageCount} 页</span>
            <button className="secondary-button compact" type="button" disabled={page >= pageCount} onClick={() => changePage(page + 1)}>下一页</button>
          </div>
        ) : null}
      </section>
    </div>
  )
}

function projectListPath(filters: ProjectFilterValues, page: number): string {
  const params = new URLSearchParams()
  if (filters.search) params.append("search", filters.search)
  if (filters.status) params.append("status", filters.status)
  if (filters.leaderUserId) params.append("leader_user_id", filters.leaderUserId)
  if (filters.industry) params.append("industry", filters.industry)
  if (filters.moduleKey) params.append("module_key", filters.moduleKey)
  params.append("page", String(page))
  params.append("page_size", String(PAGE_SIZE))
  return `/api/v1/projects?${params.toString()}`
}

function normalizeFilters(filters: ProjectFilterValues): ProjectFilterValues {
  return {
    ...filters,
    search: filters.search.trim(),
    industry: filters.industry.trim(),
    moduleKey: filters.moduleKey.trim(),
  }
}

function filterOptionsFrom(projects: ProjectDto[]): ProjectFilterOptions {
  const leaders = new Map<string, ProjectDto["leader"]>()
  const industries = new Set<string>()
  const modules = new Map<string, { key: string; name: string }>()
  for (const project of projects) {
    leaders.set(project.leader.id, project.leader)
    industries.add(project.industry)
    for (const module of project.modules) modules.set(module.module_key, { key: module.module_key, name: module.name })
  }
  return {
    leaders: [...leaders.values()].sort((left, right) => left.display_name.localeCompare(right.display_name, "zh-CN")),
    industries: [...industries].sort((left, right) => left.localeCompare(right, "zh-CN")),
    modules: [...modules.values()].sort((left, right) => left.name.localeCompare(right.name, "zh-CN")),
  }
}

function projectStatusLabel(status: ProjectStatus): string {
  return {
    draft: "草稿",
    active: "进行中",
    paused: "已暂停",
    completed: "已完成",
    cancelled: "已取消",
  }[status]
}

function projectStatusClass(status: ProjectStatus): string {
  if (status === "active" || status === "completed") return "success"
  if (status === "paused") return "warning"
  return "muted"
}

function projectListError(error: unknown): string {
  if (error instanceof ApiClientError && error.code === "stale_session_response") return "登录会话已更改，请重新加载项目。"
  return "项目加载失败，请稍后重试。"
}

function facetLoadError(error: unknown): string {
  if (error instanceof ApiClientError && error.code === "stale_session_response") return "登录会话已更改，请重新加载筛选项。"
  return "筛选项加载失败，请稍后重试。"
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError"
}
