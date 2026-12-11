import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { renderWithProviders } from '../../test/helpers'
import WrappedHost, { WrappedBanner, WrappedUsageCard } from './WrappedHost'
import type { WrappedData } from './wrappedData'

// html-to-image needs a canvas jsdom does not have; the export is stood in for.
const toBlobMock = vi.fn(async () => new Blob(['png-bytes'], { type: 'image/png' }))
vi.mock('html-to-image', () => ({ toBlob: (...args: unknown[]) => toBlobMock(...args) }))

const DATA: WrappedData = {
  year: 2026,
  turns: 120,
  hours: 48.4,
  credits: 900,
  on_their_own: 30,
  on_their_own_share: 0.25,
  models: [
    { model: 'claude-opus-4.5', turns: 90, share: 0.75 },
    { model: '', turns: 30, share: 0.25 },
  ],
  busiest_day: '2026-03-03',
  busiest_sessions: 12,
  usual_sessions: 4,
  weekly_hours: Array.from({ length: 53 }, (_, i) => (i % 5)),
}

const usageWrapped = vi.fn(async (): Promise<WrappedData> => DATA)
const dashboardConfig = vi.fn(async (): Promise<Record<string, unknown>> => ({
  social_share_enabled: true,
  social_share_sites: ['x', 'linkedin'],
}))
vi.mock('../../api/client', async (orig) => {
  const real = await orig<typeof import('../../api/client')>()
  return {
    ...real,
    api: { ...real.api, usageWrapped: () => usageWrapped(), dashboardConfig: () => dashboardConfig() },
  }
})

const renderAll = () => renderWithProviders(
  <>
    <WrappedHost />
    <WrappedBanner />
    <WrappedUsageCard />
  </>,
)

describe('Wrapped', () => {
  const origShare = Object.getOwnPropertyDescriptor(navigator, 'share')
  const origCanShare = Object.getOwnPropertyDescriptor(navigator, 'canShare')

  beforeEach(() => {
    localStorage.clear()
    toBlobMock.mockClear()
    usageWrapped.mockReset().mockResolvedValue(DATA)
    dashboardConfig.mockReset()
    dashboardConfig.mockResolvedValue({ social_share_enabled: true, social_share_sites: ['x', 'linkedin'] })
    URL.createObjectURL = vi.fn(() => 'blob:mock')
    URL.revokeObjectURL = vi.fn()
  })
  afterEach(() => {
    vi.restoreAllMocks()
    for (const [name, desc] of [['share', origShare], ['canShare', origCanShare]] as const) {
      if (desc) Object.defineProperty(navigator, name, desc)
      else delete (navigator as unknown as Record<string, unknown>)[name]
    }
  })

  it('shows the banner once, and opening it starts the story', async () => {
    renderAll()
    fireEvent.click(await screen.findByTestId('wrapped-open'))

    expect(screen.queryByTestId('wrapped-open')).toBeNull()
    expect(await screen.findByRole('dialog')).toHaveTextContent('2026')
    expect(localStorage.getItem('kirocrew.wrapped.seen')).toBe('2026')
  })

  it('does not show the banner again once it was seen', async () => {
    localStorage.setItem('kirocrew.wrapped.seen', '2026')
    renderAll()
    await screen.findByTestId('wrapped-usage-share')

    expect(screen.queryByTestId('wrapped-open')).toBeNull()
  })

  it('draws no share control while the share policy is off', async () => {
    dashboardConfig.mockResolvedValue({ social_share_enabled: false, social_share_sites: [] })
    renderAll()
    fireEvent.click(await screen.findByTestId('wrapped-open'))
    await screen.findByRole('dialog')
    await act(async () => { await dashboardConfig.mock.results.at(-1)?.value })

    expect(screen.queryByTestId('wrapped-card-share')).toBeNull()
    expect(screen.queryByTestId('wrapped-usage-share')).toBeNull()
  })

  it('unticking a stat takes it off the summary image', async () => {
    renderAll()
    fireEvent.click(await screen.findByTestId('wrapped-usage-share'))
    const sheet = await screen.findByRole('dialog', { name: /2026/ })

    expect(sheet).toHaveTextContent('Claude Opus 4.5')
    fireEvent.click(within(sheet).getByRole('checkbox', { name: /top model/i }))

    expect(sheet).not.toHaveTextContent('Claude Opus 4.5')
  })

  it('with a share panel and a restricted policy, Share offers only permitted intents and local copy', async () => {
    dashboardConfig.mockResolvedValue({ social_share_enabled: true, social_share_sites: ['x'] })
    const share = vi.fn()
    Object.defineProperty(navigator, 'canShare', { value: () => true, configurable: true })
    Object.defineProperty(navigator, 'share', { value: share, configurable: true })
    renderAll()
    fireEvent.click(await screen.findByTestId('wrapped-usage-share'))
    expect(screen.queryByTestId('wrapped-copy')).toBeNull()
    await waitFor(() => expect(screen.getByTestId('wrapped-share')).toBeEnabled())
    fireEvent.click(screen.getByTestId('wrapped-share'))

    const menu = await screen.findByTestId('wrapped-share-menu')
    expect(within(menu).getByText('X')).toBeInTheDocument()
    expect(within(menu).queryByText('LinkedIn')).toBeNull()
    expect(within(menu).getByText('Instagram')).toBeInTheDocument()
    expect(within(menu).getByTestId('wrapped-copy')).toHaveRole('menuitem')
    expect(share).not.toHaveBeenCalled()
  })

  it('omits hours from the shared caption when Hours is unticked', async () => {
    const share = vi.fn()
    Object.defineProperty(navigator, 'canShare', { value: () => true, configurable: true })
    Object.defineProperty(navigator, 'share', { value: share, configurable: true })
    renderAll()
    fireEvent.click(await screen.findByTestId('wrapped-usage-share'))
    fireEvent.click(await screen.findByRole('checkbox', { name: /hours worked/i }))
    await waitFor(() => expect(screen.getByTestId('wrapped-share')).toBeEnabled())
    fireEvent.click(screen.getByTestId('wrapped-share'))
    await waitFor(() => expect(share).toHaveBeenCalledOnce())
    expect(share.mock.calls[0][0].text).toContain('2026')
    expect(share.mock.calls[0][0].text).not.toMatch(/48|hours?/i)
  })

  it('checks the site policy after export before handing files to the device', async () => {
    const share = vi.fn()
    Object.defineProperty(navigator, 'canShare', { value: () => true, configurable: true })
    Object.defineProperty(navigator, 'share', { value: share, configurable: true })
    renderAll()
    fireEvent.click(await screen.findByTestId('wrapped-usage-share'))
    await waitFor(() => expect(screen.getByTestId('wrapped-share')).toBeEnabled())
    toBlobMock.mockImplementationOnce(async () => {
      dashboardConfig.mockResolvedValue({ social_share_enabled: true, social_share_sites: ['x'] })
      return new Blob(['png'], { type: 'image/png' })
    })
    fireEvent.click(screen.getByTestId('wrapped-share'))
    expect(await screen.findByRole('alert')).toHaveTextContent(/policy/i)
    expect(share).not.toHaveBeenCalled()
  })

  it('does not open a site revoked during export', async () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null)
    dashboardConfig.mockResolvedValue({ social_share_enabled: true, social_share_sites: ['x'] })
    renderAll()
    fireEvent.click(await screen.findByTestId('wrapped-usage-share'))
    await waitFor(() => expect(screen.getByTestId('wrapped-share')).toBeEnabled())
    fireEvent.click(screen.getByTestId('wrapped-share'))
    const site = await screen.findByRole('menuitem', { name: 'X' })
    await waitFor(() => expect(site).toBeEnabled())
    toBlobMock.mockImplementationOnce(async () => {
      dashboardConfig.mockResolvedValue({ social_share_enabled: true, social_share_sites: [] })
      return new Blob(['png'], { type: 'image/png' })
    })
    fireEvent.click(site)
    expect(await screen.findByRole('alert')).toHaveTextContent(/policy/i)
    expect(open).not.toHaveBeenCalled()
  })

  it('reports an export failure without a success toast', async () => {
    renderAll()
    fireEvent.click(await screen.findByTestId('wrapped-usage-share'))
    toBlobMock.mockRejectedValueOnce(new Error('PNG failed'))
    fireEvent.click(screen.getByTestId('wrapped-download'))
    expect(await screen.findByRole('alert')).toHaveTextContent('PNG failed')
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('reports a failed usage read on the usage card only', async () => {
    usageWrapped.mockRejectedValue(new Error('Usage unavailable'))
    renderAll()
    expect(await screen.findByRole('alert')).toHaveTextContent('Usage unavailable')
    expect(screen.queryByTestId('wrapped-open')).toBeNull()
  })

  it('with a share panel, Share hands it all five card images', async () => {
    const share = vi.fn(async () => {})
    Object.defineProperty(navigator, 'canShare', { value: () => true, configurable: true })
    Object.defineProperty(navigator, 'share', { value: share, configurable: true })
    renderAll()
    fireEvent.click(await screen.findByTestId('wrapped-open'))
    for (let i = 0; i < 4; i++) fireEvent.click(await screen.findByTestId('wrapped-next'))
    fireEvent.click(await screen.findByTestId('wrapped-share-all'))
    await waitFor(() => expect(screen.getByTestId('wrapped-share')).toBeEnabled())
    fireEvent.click(screen.getByTestId('wrapped-share'))

    await waitFor(() => expect(share).toHaveBeenCalledTimes(1))
    const arg = (share.mock.calls[0] as unknown as [{ files: File[] }])[0]
    expect(arg.files.map(f => f.name)).toEqual([1, 2, 3, 4, 5].map(n => `kiro-crew-wrapped-2026-${n}.png`))
    expect(screen.queryByTestId('wrapped-share-menu')).toBeNull()
  })
})
