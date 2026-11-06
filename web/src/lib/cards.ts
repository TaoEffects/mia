import type { Card } from './api';

/** Only absolute web links can reach a card's href, including saved messages. */
export function safeCards(cards: Card[] | undefined): Card[] {
	return (cards ?? []).filter((card) => {
		try {
			const url = new URL(card.url);
			return url.protocol === 'https:' || url.protocol === 'http:';
		} catch {
			return false;
		}
	});
}
