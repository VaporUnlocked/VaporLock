"""Image collection translations: Chinese, German, Russian, French."""
ROWS = {
    'Image collection': ('图像采集', 'Bildsammlung', 'Сбор изображений', 'Collecte d’images'),
    'Collection status': ('采集状态', 'Sammlungsstatus', 'Состояние сбора', 'État de la collecte'),
    'Image folder': ('图像文件夹', 'Bildordner', 'Папка изображений', 'Dossier des images'),
    'Choose image folder': ('选择图像文件夹', 'Bildordner auswählen', 'Выберите папку изображений', 'Choisir le dossier des images'),
    'Save images from your capture session.': (
        '保存捕获会话中的图像。', 'Speichern Sie Bilder aus Ihrer Erfassungssitzung.',
        'Сохраняйте изображения из сеанса захвата.', 'Enregistrez des images de votre session de capture.'),
    'Save clean source images, without annotations, during a session.': (
        '在会话期间保存不含标注的原始图像。', 'Speichert während einer Sitzung saubere Quellbilder ohne Markierungen.',
        'Сохраняет во время сеанса исходные изображения без разметки.', 'Enregistre des images sources sans annotations pendant une session.'),
    'Captured images are saved in the images folder inside this folder. Leave blank to use the datasets folder in VaporLock.': (
        '捕获的图像保存在此文件夹内的 images 文件夹中。留空则使用 VaporLock 的 datasets 文件夹。',
        'Erfasste Bilder werden im Unterordner images gespeichert. Leer lassen, um den Ordner datasets in VaporLock zu verwenden.',
        'Изображения сохраняются во вложенной папке images. Оставьте поле пустым, чтобы использовать папку datasets в VaporLock.',
        'Les images sont enregistrées dans le sous-dossier images. Laissez vide pour utiliser le dossier datasets de VaporLock.'),
    'Compression quality for saved images.': (
        '所保存图像的压缩质量。', 'Komprimierungsqualität der gespeicherten Bilder.',
        'Качество сжатия сохраняемых изображений.', 'Qualité de compression des images enregistrées.'),
    'Save when the highest confidence in the live detection feed meets this threshold. Detections filtered out of the feed cannot trigger capture.': (
        '当实时检测中的最高置信度达到此阈值时保存。已被过滤的检测不会触发采集。',
        'Speichert, wenn die höchste Konfidenz der Live-Erkennung diesen Schwellenwert erreicht. Herausgefilterte Erkennungen lösen keine Aufnahme aus.',
        'Сохраняет, когда наибольшая уверенность в потоке обнаружений достигает этого порога. Отфильтрованные обнаружения не запускают сохранение.',
        'Enregistre lorsque la confiance la plus élevée de la détection en direct atteint ce seuil. Les détections filtrées ne déclenchent pas d’enregistrement.'),
    'Current image folder: {path}': (
        '当前图像文件夹：{path}', 'Aktueller Bildordner: {path}', 'Текущая папка изображений: {path}', 'Dossier actuel des images : {path}'),
    'Collection storage is unavailable. Review the image folder.': (
        '采集存储不可用。请检查图像文件夹。', 'Der Speicher für die Sammlung ist nicht verfügbar. Prüfen Sie den Bildordner.',
        'Хранилище для сбора недоступно. Проверьте папку изображений.', 'Le stockage de la collecte est indisponible. Vérifiez le dossier des images.'),
    'The source cannot provide the requested sample size. Choose smaller dimensions in Image collection.': (
        '源无法提供所需的样本尺寸。请在图像采集中选择较小的尺寸。',
        'Die Quelle kann die gewünschte Größe nicht liefern. Wählen Sie unter Bildsammlung kleinere Maße.',
        'Источник не может предоставить запрошенный размер. Выберите меньшие размеры в разделе «Сбор изображений».',
        'La source ne peut pas fournir la taille demandée. Choisissez des dimensions plus petites dans Collecte d’images.'),
    'On the next start, compatible models receive GPU frames. Preview and image collection can still copy the pixels they need.': (
        '下次启动时，兼容的模型将接收 GPU 帧。预览和图像采集仍可复制所需的像素。',
        'Beim nächsten Start erhalten kompatible Modelle GPU-Bilder. Vorschau und Bildsammlung können weiterhin benötigte Pixel kopieren.',
        'При следующем запуске совместимые модели получат кадры GPU. Предпросмотр и сбор изображений по-прежнему могут копировать нужные пиксели.',
        'Au prochain démarrage, les modèles compatibles reçoivent des images GPU. L’aperçu et la collecte peuvent toujours copier les pixels nécessaires.'),
    'Draw active tracking information over the debug preview. Saved source frames are always unannotated.': (
        '在调试预览上绘制当前跟踪信息。保存的源帧始终不含标注。',
        'Zeichnet aktive Tracking-Informationen über die Debug-Vorschau. Gespeicherte Quellbilder enthalten keine Markierungen.',
        'Отображает данные отслеживания поверх отладочного предпросмотра. Сохранённые исходные кадры не содержат разметки.',
        'Dessine les informations de suivi sur l’aperçu de débogage. Les images sources enregistrées ne sont jamais annotées.'),
}
