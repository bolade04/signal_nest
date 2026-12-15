import { getResponse, http, HttpResponse } from 'msw';
import { within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { App } from '@/App';
import { API_PREFIX } from '@/api/config';
import { handlers } from '@/test/handlers';
import { server } from '@/test/server';
import { renderApp } from '@/test/utils';

describe('opportunity detail', () => {
  it('separates observed evidence from AI inference and flags simulated data', async () => {
    const screen = renderApp(<App />, { route: '/opportunities/opp-loc-dallas-0' });

    expect(await screen.findByRole('heading', { name: /Dallas customers want faster delivery 1/i })).toBeInTheDocument();

    // The two epistemically-distinct sections must both be present and labelled.
    expect(screen.getByRole('heading', { name: /observed evidence/i })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /ai inference/i })).toBeInTheDocument();

    // A traceable source link is exposed.
    const sourceLinks = screen.getAllByRole('link', { name: /view source|source/i });
    expect(sourceLinks.length).toBeGreaterThan(0);
    expect(sourceLinks[0]).toHaveAttribute('href', 'https://example.com/article');

    // Known-limitation disclosure and simulated labelling.
    expect(screen.getByText(/Known limitation/i)).toBeInTheDocument();
    expect(screen.getAllByText(/Simulated/i).length).toBeGreaterThan(0);
  });

  it('lets the user change an opportunity status', async () => {
    const screen = renderApp(<App />, { route: '/opportunities/opp-loc-dallas-0' });
    await screen.findByRole('heading', { name: /Dallas customers want faster delivery 1/i });

    await screen.user.click(screen.getByRole('button', { name: /^save$/i }));
    expect(await screen.findByText(/marked as saved/i)).toBeInTheDocument();
  });

  it('renders no link for an evidence source_url outside the http(s) allow-list', async () => {
    // Once live sources exist (P6-DATA-1) these values come from third parties; the
    // page must never hand a javascript:/data: value to href (P6-AUTH-5 residual).
    server.use(
      http.get(`*${API_PREFIX}/workspaces/:ws/opportunities/:id`, async ({ request }) => {
        // Start from the shared fixture's own answer, then poison only the links.
        const original = await getResponse(handlers, request);
        const body = (await original!.json()) as {
          observed_evidence: Array<Record<string, unknown>>;
          validation_evidence: Array<Record<string, unknown>>;
        };
        body.observed_evidence = body.observed_evidence.map((item) => ({ ...item, source_url: 'javascript:alert(1)' }));
        body.validation_evidence = body.validation_evidence.map((item) => ({ ...item, source_url: 'data:text/html,<script>alert(1)</script>' }));
        return HttpResponse.json(body);
      }),
    );
    const screen = renderApp(<App />, { route: '/opportunities/opp-loc-dallas-0' });
    await screen.findByRole('heading', { name: /Dallas customers want faster delivery 1/i });

    // The evidence itself still renders; only the unsafe links are withheld.
    expect(screen.getByText(/reports of rising demand/i)).toBeInTheDocument();
    expect(screen.getByText(/Corroborated by a local news mention/i)).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /view source|^source$/i })).toBeNull();
    for (const anchor of Array.from(document.querySelectorAll('a[href]'))) {
      expect(anchor.getAttribute('href')).not.toMatch(/^(javascript|data):/i);
    }
  });

  // A synthetic, invented source: no real publisher, licence statement or market.
  const withNotice = (extra: Record<string, unknown>) =>
    http.get(`*${API_PREFIX}/workspaces/:ws/opportunities/:id`, async ({ request }) => {
      const original = await getResponse(handlers, request);
      const body = (await original!.json()) as { observed_evidence: Array<Record<string, unknown>> };
      body.observed_evidence = body.observed_evidence.map((item) => ({
        ...item,
        source_key: 'examplia-gazette',
        publisher: 'Examplia Gazette Ltd (synthetic)',
        delivery: 'live',
        ...extra,
      }));
      return HttpResponse.json(body);
    });

  it('shows the publisher, the licence notice and its link beside each live evidence item', async () => {
    server.use(
      withNotice({
        attribution: 'Contains synthetic test information licensed under the Example Licence 1.0.',
        licence_url: 'https://licence.example.test/1.0',
      }),
    );
    const screen = renderApp(<App />, { route: '/opportunities/opp-loc-dallas-0' });
    await screen.findByRole('heading', { name: /Dallas customers want faster delivery 1/i });

    expect(screen.getByTestId('evidence-publisher')).toHaveTextContent('Published by Examplia Gazette Ltd (synthetic)');
    const notice = screen.getByTestId('source-notice');
    expect(notice).toHaveTextContent('Contains synthetic test information licensed under the Example Licence 1.0.');
    const link = within(notice).getByRole('link', {
      name: 'Licence for Examplia Gazette Ltd (synthetic) (opens in a new tab)',
    });
    expect(link).toHaveAttribute('href', 'https://licence.example.test/1.0');
    // A new tab that can neither reach back into this one nor learn its address.
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    // Inside a sentence, colour alone would not mark it as a link.
    expect(link).toHaveClass('underline');
  });

  it('gives the licence links of two publishers on one page different names', async () => {
    const entry = (publisher: string, licence: string) => ({
      source_type: 'rss_news',
      excerpt: `Text from ${publisher}.`,
      source_key: publisher.toLowerCase(),
      publisher,
      attribution: 'Synthetic notice.',
      licence_url: licence,
    });
    server.use(
      http.get(`*${API_PREFIX}/workspaces/:ws/opportunities/:id`, async ({ request }) => {
        const original = await getResponse(handlers, request);
        const body = (await original!.json()) as Record<string, unknown>;
        return HttpResponse.json({
          ...body,
          observed_evidence: [
            entry('Alpha', 'https://alpha.example.test/licence'),
            entry('Beta', 'https://beta.example.test/licence'),
            { ...entry('Gamma', 'https://gamma.example.test/licence'), publisher: null, attribution: null },
          ],
        });
      }),
    );
    const screen = renderApp(<App />, { route: '/opportunities/opp-loc-dallas-0' });
    await screen.findByRole('heading', { name: /Dallas customers want faster delivery 1/i });

    const links = screen.getAllByRole('link', { name: /^licence/i });
    expect(links.map((a) => [a.textContent, a.getAttribute('href')])).toEqual([
      ['Licence for Alpha (opens in a new tab)', 'https://alpha.example.test/licence'],
      ['Licence for Beta (opens in a new tab)', 'https://beta.example.test/licence'],
      ['Licence for this source (opens in a new tab)', 'https://gamma.example.test/licence'],
    ]);
  });

  it('keeps the notice text but renders no link for a licence_url outside the allow-list', async () => {
    server.use(withNotice({ attribution: 'Synthetic notice.', licence_url: 'javascript:alert(1)' }));
    const screen = renderApp(<App />, { route: '/opportunities/opp-loc-dallas-0' });
    await screen.findByRole('heading', { name: /Dallas customers want faster delivery 1/i });

    const notice = screen.getByTestId('source-notice');
    expect(notice).toHaveTextContent('Synthetic notice.');
    expect(within(notice).queryByRole('link')).toBeNull();
  });

  it('shows no publisher or notice for evidence that carries none (fixture and simulated data)', async () => {
    const screen = renderApp(<App />, { route: '/opportunities/opp-loc-dallas-0' });
    await screen.findByRole('heading', { name: /Dallas customers want faster delivery 1/i });
    expect(screen.queryByTestId('evidence-publisher')).toBeNull();
    expect(screen.queryByTestId('source-notice')).toBeNull();
  });
});
