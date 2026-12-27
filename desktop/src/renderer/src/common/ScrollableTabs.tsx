import { useLayoutEffect, useRef, useState, type ReactNode } from "react"

/** 仅滚动标签栏，避免切换页签时把整个工作区滚回顶部。 */
export function ScrollableTabs({ selected, children }: {
  selected: string
  children: ReactNode
}) {
  const container = useRef<HTMLDivElement>(null)
  const [edges, setEdges] = useState({ left: false, right: false })

  function rail() {
    return container.current?.querySelector<HTMLElement>('[role="tablist"]')
  }

  function measure() {
    const node = rail()
    if (!node) return
    const left = node.scrollLeft > 1
    const right = node.scrollWidth - node.clientWidth - node.scrollLeft > 1
    setEdges((old) => old.left === left && old.right === right ? old : { left, right })
  }

  useLayoutEffect(() => {
    const node = rail()
    if (!node) return
    function reveal() {
      const active = node?.querySelector('[aria-selected="true"]')
      if (node && active) {
        const bounds = node.getBoundingClientRect()
        const tab = active.getBoundingClientRect()
        if (tab.left < bounds.left) node.scrollLeft += tab.left - bounds.left - 5
        else if (tab.right > bounds.right) node.scrollLeft += tab.right - bounds.right + 5
      }
      measure()
    }
    reveal()
    node.addEventListener("scroll", measure)
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(reveal)
    observer?.observe(node)
    return () => {
      observer?.disconnect()
      node.removeEventListener("scroll", measure)
    }
  }, [selected])

  function arrow(side: "left" | "right") {
    return (
      <button type="button" className="tab-scroll" disabled={!edges[side]}
        aria-label={side === "left" ? "向左滚动标签" : "向右滚动标签"}
        onClick={() => {
          const node = rail()
          if (node) node.scrollLeft += (side === "left" ? -1 : 1) * Math.max(80, node.clientWidth - 90)
        }}>
        <svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
          <path d={side === "left" ? "m13 4-6 6 6 6" : "m7 4 6 6-6 6"} />
        </svg>
      </button>
    )
  }

  const overflow = edges.left || edges.right
  return (
    <div className="project-sticky-navigation scrollable-tabs" ref={container}>
      {overflow && arrow("left")}
      {children}
      {overflow && arrow("right")}
    </div>
  )
}
