import { safeExternalHref } from '@/lib/links';

/**
 * The notice a live source's licence asks for beside its text, and the licence link.
 *
 * Used wherever the source's own words are shown, so every place carries the same notice
 * and filters the link the same way. Renders nothing when there is neither (fixture and
 * simulated data). The link's accessible name carries the publisher: one page can cite
 * several licences, and links are also read as a list, without the sentence around them. It
 * is underlined because inside a sentence colour alone does not mark a link.
 */
export function SourceNotice({
  publisher,
  attribution,
  licenceUrl,
}: {
  publisher: string | null | undefined;
  attribution: string | null | undefined;
  licenceUrl: unknown;
}) {
  const licenceHref = safeExternalHref(licenceUrl);
  if (!attribution && !licenceHref) return null;
  return (
    <p className="mt-1 text-xs text-muted-foreground" data-testid="source-notice">
      {attribution}
      {attribution && licenceHref ? ' ' : null}
      {licenceHref ? (
        <a
          href={licenceHref}
          target="_blank"
          rel="noopener noreferrer"
          className="font-medium text-primary underline"
        >
          Licence
          <span className="sr-only"> for {publisher || 'this source'} (opens in a new tab)</span>
        </a>
      ) : null}
    </p>
  );
}
