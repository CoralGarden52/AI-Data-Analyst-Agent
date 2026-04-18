export function downloadMarkdownReport(content: string, question: string): void {
  const safeQuestion = question
    .replace(/[\\/:*?"<>|]/g, '')
    .replace(/\s+/g, '_')
    .slice(0, 24) || 'analysis'
  const date = new Date().toISOString().slice(0, 10)
  const filename = `report_${safeQuestion}_${date}.md`
  const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}
