"""Proposed C014 Collection copy; controls follow accepted direction, status rows await review."""
ROWS = {
    'Saved source images: {saved}.': (
        '已保存源图像：{saved}。', 'Gespeicherte Quellbilder: {saved}.',
        'Сохранено исходных изображений: {saved}.', 'Images sources enregistrées : {saved}.'),
    'Detection condition': ('检测条件', 'Erkennungsbedingung', 'Условие обнаружения', 'Condition de détection'),
    'Minimum capture confidence': ('最低采集置信度', 'Minimale Aufnahme-Konfidenz', 'Минимальная уверенность для сбора', 'Confiance minimale de capture'),
    'Only capture frames with a qualifying detection': (
        '仅在当前帧存在符合条件的检测时采集', 'Nur Bilder mit einer passenden Erkennung aufnehmen',
        'Сохранять кадры только при подходящем обнаружении', 'Capturer seulement les images avec une détection admissible'),
    'Saved images {saved} · Skipped frames {dropped} · Queue {pending}/1 · Encoding {encoding}/1': (
        '已保存图像 {saved} · 已跳过帧 {dropped} · 队列 {pending}/1 · 编码中 {encoding}/1',
        'Bilder gespeichert {saved} · Bilder übersprungen {dropped} · Warteschlange {pending}/1 · Kodierung {encoding}/1',
        'Сохранено изображений {saved} · Пропущено кадров {dropped} · Очередь {pending}/1 · Кодируется {encoding}/1',
        'Images enregistrées {saved} · Images ignorées {dropped} · File {pending}/1 · Encodage {encoding}/1'),
    'Collection status is temporarily unavailable.': (
        '采集状态暂时不可用。', 'Der Aufnahmestatus ist vorübergehend nicht verfügbar.',
        'Состояние сбора временно недоступно.', 'L’état de la collecte est temporairement indisponible.'),
    'Collection is still finishing cleanup.': (
        '采集仍在完成清理。', 'Die Aufnahme schließt die Bereinigung noch ab.',
        'Очистка после сбора ещё выполняется.', 'Le nettoyage de la collecte est encore en cours.'),
    'Capture confidence is unavailable for this model or frame.': (
        '此模型或当前帧无法提供采集置信度。', 'Die Aufnahme-Konfidenz ist für dieses Modell oder Bild nicht verfügbar.',
        'Уверенность для сбора недоступна для этой модели или кадра.', 'La confiance de capture est indisponible pour ce modèle ou cette image.'),
    'Capture settings are invalid. Review confidence, interval and quality.': (
        '采集设置无效。请检查置信度、间隔和画质。',
        'Die Aufnahmeeinstellungen sind ungültig. Konfidenz, Intervall und Qualität prüfen.',
        'Неверные настройки сбора. Проверьте уверенность, интервал и качество.',
        'Les réglages de capture sont invalides. Vérifiez la confiance, l’intervalle et la qualité.'),
    'Collection sample could not be saved.': (
        '未能保存采集样本。', 'Das Aufnahmebild konnte nicht gespeichert werden.',
        'Не удалось сохранить образец сбора.', 'L’image collectée n’a pas pu être enregistrée.'),
}

ROWS.update({
    'Profile could not be saved. Current changes are still unsaved.': (
        '无法保存配置。当前更改尚未保存。', 'Das Profil konnte nicht gespeichert werden. Die aktuellen Änderungen bleiben ungespeichert.',
        'Сохранить профиль не удалось. Текущие изменения остаются несохранёнными.', 'Le profil n’a pas pu être enregistré. Les modifications actuelles ne sont pas enregistrées.'),
    'Delete unannotated images': ('删除未标注图像', 'Unannotierte Bilder löschen', 'Удалять изображения без разметки', 'Supprimer les images sans annotation'),
    'The previous profile could not be restored. The default profile is active.': (
        '无法恢复上次的配置。当前使用默认配置。', 'Das vorherige Profil konnte nicht wiederhergestellt werden. Das Standardprofil ist aktiv.',
        'Восстановить предыдущий профиль не удалось. Активен профиль по умолчанию.', 'Le profil précédent n’a pas pu être restauré. Le profil par défaut est actif.'),
    'The previous profile could not be restored. Default settings are active.': (
        '无法恢复上次的配置。当前使用默认设置。', 'Das vorherige Profil konnte nicht wiederhergestellt werden. Die Standardeinstellungen sind aktiv.',
        'Восстановить предыдущий профиль не удалось. Активны настройки по умолчанию.', 'Le profil précédent n’a pas pu être restauré. Les réglages par défaut sont actifs.'),
    'Last saved image: {path}': ('最近保存的图像：{path}', 'Zuletzt gespeichertes Bild: {path}', 'Последнее сохранённое изображение: {path}', 'Dernière image enregistrée : {path}'),
    'Saved profile: {path}': ('配置已保存：{path}', 'Profil gespeichert: {path}', 'Профиль сохранён: {path}', 'Profil enregistré : {path}'),
    'Profile save is unavailable while authorization or a profile transition is pending.': (
        '授权或配置切换尚未完成时，无法保存配置。', 'Das Profil kann während einer ausstehenden Autorisierung oder eines Profilwechsels nicht gespeichert werden.',
        'Сохранение профиля недоступно во время проверки доступа или смены профиля.', 'L’enregistrement est indisponible pendant l’autorisation ou le changement de profil.'),
    'Profile changed before saving. Save again with the current settings.': (
        '保存前配置已更改。请重新保存当前设置。', 'Das Profil wurde vor dem Speichern geändert. Aktuelle Einstellungen erneut speichern.',
        'Профиль изменился до сохранения. Сохраните текущие настройки ещё раз.', 'Le profil a changé avant l’enregistrement. Enregistrez à nouveau les réglages actuels.'),
    'Profile was applied, but its startup selection could not be remembered.': (
        '配置已应用，但无法记住启动时的配置选择。', 'Das Profil wurde angewendet, aber die Auswahl für den nächsten Start konnte nicht gespeichert werden.',
        'Профиль применён, но выбор для следующего запуска сохранить не удалось.', 'Le profil a été appliqué, mais son choix pour le prochain démarrage n’a pas pu être mémorisé.'),
})
