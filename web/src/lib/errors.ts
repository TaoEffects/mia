// Only public error codes are shown. Raw server errors and traces stay out of the interface.
const messages = {
  file_too_large: ['ce fichier est trop gros (20 mo maximum). choisis une version plus légère.', 'ファイルが大きすぎます（最大20 mb）。小さいファイルを選んでね。'],
  file_type_refused: ['ce type de fichier est refusé. pour une photo, utilise jpeg, png, webp ou gif.', 'この形式は使えません。写真は jpeg・png・webp・gif を選んでね。'],
  too_many_pixels: ['cette photo dépasse 50 millions de pixels. réduis sa résolution avant de l’envoyer.', '写真が5000万画素を超えています。解像度を下げてから送ってね。'],
  file_invalid: ['ce fichier est illisible ou abîmé. essaie de l’exporter à nouveau.', 'ファイルを読み取れません。もう一度書き出して試してね。'],
  file_processing_limit: ['ce fichier est trop complexe à lire. essaie une version plus légère.', 'ファイルの処理に必要な容量や時間が上限を超えました。小さいファイルで試してね。'],
  file_quota: ['l’espace pour les fichiers est plein. demande à la personne qui administre mia de libérer de la place.', 'ファイル用の空き容量が足りません。管理者に確認してもらってね。'],
  file_forbidden: ['l’envoi de ce fichier est désactivé pour ce compte. vérifie les réglages.', 'このアカウントではファイルを送れません。設定を確認してね。'],
  file_timeout: ['l’envoi du fichier a pris trop de temps. vérifie la connexion puis réessaie.', '送信に時間がかかりすぎました。接続を確認してもう一度試してね。'],
  server_busy: ['le serveur est occupé. réessaie dans un instant.', 'サーバーは使用中です。少し待ってからもう一度試してね。'],
  image_unavailable: ['le modèle d’images est indisponible. réessaie dans un instant.', '画像モデルに接続できません。少し待ってからもう一度試してね。'],
  image_failed: ['le modèle d’images n’a pas pu terminer ce dessin. réessaie ; si cela continue, montre le journal à la personne qui administre mia.', '画像モデルが描画を完了できませんでした。もう一度試して、続く場合は 管理者にログを見てもらってね。'],
  image_timeout: ['le dessin prend trop de temps. mia attend sa fin avant de libérer le serveur.', '描画に時間がかかっています。完了を確認するまでサーバーを確保しています。'],
  connection_lost: ['la connexion à mia a été coupée. vérifie le réseau puis réessaie.', 'mia との接続が切れました。ネットワークを確認してもう一度試してね。'],
} as const;
export type ErrorCode = keyof typeof messages;
export function knownError(code: unknown): code is ErrorCode {
  return typeof code === 'string' && Object.hasOwn(messages, code);
}
export function errorText(code: ErrorCode, ja: boolean): string {
  return messages[code][ja ? 1 : 0];
}
export function fileError(error: unknown): ErrorCode {
  const e = error as { status?: number; message?: string };
  let detail: unknown = e?.message;
  try { detail = JSON.parse(e?.message ?? '').detail; } catch { /* network error or plain code */ }
  if (knownError(detail)) return detail;
  if (e?.status === 413) return String(detail).includes('espace') ? 'file_quota' : 'file_too_large';
  if (e?.status === 415) return 'file_type_refused';
  if (e?.status === 429) return 'server_busy';
  if (e?.status === 507) return 'file_quota';
  if (e?.status === 403) return 'file_forbidden';
  if (e?.status === 408) return 'file_timeout';
  if (e?.status === 400) return 'file_invalid';
  if (e?.status && e.status >= 500) return 'server_busy';
  return 'connection_lost';
}
