import { describe, it, expect } from 'vitest'
import { render, screen, act, fireEvent } from '@testing-library/react'
import { PageProvider, usePage, ALL_PAGES } from '../pages/PageProvider'

function Probe() {
  const { page, navigateTo } = usePage()
  return (
    <div>
      <span data-testid="page">{page}</span>
      <button onClick={() => navigateTo('spending')}>spending</button>
      <button onClick={() => navigateTo('savings')}>savings</button>
      <button onClick={() => navigateTo('home')}>home</button>
      <button onClick={() => navigateTo('profile')}>profile</button>
    </div>
  )
}

describe('PageProvider', () => {
  it('exposes all 6 page IDs in tab order', () => {
    expect(ALL_PAGES).toEqual([
      'home',
      'spending',
      'savings',
      'mortgage',
      'rewards',
      'profile',
    ])
  })

  it('defaults to home and navigates between valid pages while updating document.title', () => {
    render(
      <PageProvider>
        <Probe />
      </PageProvider>,
    )
    expect(screen.getByTestId('page').textContent).toBe('home')
    expect(document.title).toBe('Cloudbank — Home')

    act(() => {
      fireEvent.click(screen.getByText('savings'))
    })
    expect(screen.getByTestId('page').textContent).toBe('savings')
    expect(document.title).toBe('Cloudbank — Savings')

    act(() => {
      fireEvent.click(screen.getByText('home'))
    })
    expect(screen.getByTestId('page').textContent).toBe('home')
    expect(document.title).toBe('Cloudbank — Home')
  })
})
