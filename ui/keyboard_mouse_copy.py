"""Mouse and keyboard conversion translations: Chinese, German, Russian, French."""
ROWS = {
    'Mouse and keyboard': ('鼠标和键盘', 'Maus und Tastatur', 'Мышь и клавиатура', 'Souris et clavier'),
    'Mirror my controller combines your physical input and VaporLock movement. New virtual controller sends movement to a separate device. Mouse and keyboard turns your keys and mouse into controller input.': (
        '“镜像我的手柄”将您的实体输入与 VaporLock 移动合并。“新建虚拟手柄”将移动发送到单独的设备。“鼠标和键盘”将按键和鼠标转换为手柄输入。',
        '„Meinen Controller spiegeln“ verbindet Ihre physischen Eingaben mit VaporLock-Bewegungen. „Neuer virtueller Controller“ sendet Bewegungen an ein separates Gerät. „Maus und Tastatur“ wandelt Tasten und Maus in Controller-Eingaben um.',
        '«Дублировать мой контроллер» объединяет ваш ввод и движения VaporLock. «Новый виртуальный контроллер» отправляет движения на отдельное устройство. «Мышь и клавиатура» превращает клавиши и мышь в ввод контроллера.',
        '« Reproduire ma manette » combine vos entrées physiques et les mouvements de VaporLock. « Nouvelle manette virtuelle » envoie les mouvements vers un appareil distinct. « Souris et clavier » convertit vos touches et votre souris en entrées de manette.'),
    'Conversion on/off key': ('转换开关键', 'Taste für Umwandlung ein/aus', 'Клавиша включения преобразования', 'Touche marche/arrêt de la conversion'),
    'Conversion starts paused. Press this key in the destination app to switch it on or off.': (
        '转换启动时处于暂停状态。在目标应用中按此键可打开或关闭转换。',
        'Die Umwandlung startet pausiert. Drücken Sie diese Taste in der Zielanwendung, um sie ein- oder auszuschalten.',
        'Преобразование запускается на паузе. Нажмите эту клавишу в целевом приложении, чтобы включить или выключить его.',
        'La conversion démarre en pause. Appuyez sur cette touche dans l’application cible pour l’activer ou la désactiver.'),
    'Conversion starts paused. Press {key} in the destination app to switch it on or off.': (
        '转换启动时处于暂停状态。在目标应用中按 {key} 可打开或关闭转换。',
        'Die Umwandlung startet pausiert. Drücken Sie {key} in der Zielanwendung, um sie ein- oder auszuschalten.',
        'Преобразование запускается на паузе. Нажмите {key} в целевом приложении, чтобы включить или выключить его.',
        'La conversion démarre en pause. Appuyez sur {key} dans l’application cible pour l’activer ou la désactiver.'),
    'Mouse and keyboard conversion is on. Press {key} to pause it.': (
        '鼠标和键盘转换已打开。按 {key} 暂停。', 'Die Maus- und Tastaturumwandlung ist aktiv. Drücken Sie {key}, um sie zu pausieren.',
        'Преобразование мыши и клавиатуры включено. Нажмите {key}, чтобы приостановить.', 'La conversion souris et clavier est active. Appuyez sur {key} pour la suspendre.'),
    'Mouse and keyboard conversion is waiting for the destination app.': (
        '鼠标和键盘转换正在等待目标应用。', 'Die Maus- und Tastaturumwandlung wartet auf die Zielanwendung.',
        'Преобразование мыши и клавиатуры ожидает целевое приложение.', 'La conversion souris et clavier attend l’application cible.'),
    'Mouse and keyboard conversion is paused. Press {key} in the destination app to turn it on.': (
        '鼠标和键盘转换已暂停。在目标应用中按 {key} 打开。', 'Die Maus- und Tastaturumwandlung ist pausiert. Drücken Sie {key} in der Zielanwendung, um sie einzuschalten.',
        'Преобразование мыши и клавиатуры на паузе. Нажмите {key} в целевом приложении, чтобы включить его.', 'La conversion souris et clavier est en pause. Appuyez sur {key} dans l’application cible pour l’activer.'),
    'Mouse and keyboard conversion is selected. Start a Control session, then press the conversion key in the destination app.': (
        '已选择鼠标和键盘转换。启动控制会话，然后在目标应用中按转换键。', 'Maus- und Tastaturumwandlung ist ausgewählt. Starten Sie eine Steuerungssitzung und drücken Sie dann die Umwandlungstaste in der Zielanwendung.',
        'Выбрано преобразование мыши и клавиатуры. Запустите сеанс управления, затем нажмите клавишу преобразования в целевом приложении.', 'La conversion souris et clavier est sélectionnée. Démarrez une session de contrôle, puis appuyez sur la touche de conversion dans l’application cible.'),
    'Controller key assignments': ('手柄按键分配', 'Controller-Tastenbelegung', 'Назначение клавиш контроллера', 'Affectation des touches de la manette'),
    'Edit key assignments': ('编辑按键分配', 'Tastenbelegung bearbeiten', 'Изменить назначение клавиш', 'Modifier l’affectation des touches'),
    'Choose the key or mouse button for each controller input. The mouse itself moves the output stick.': (
        '为每个手柄输入选择按键或鼠标按钮。鼠标移动控制输出摇杆。', 'Wählen Sie für jede Controller-Eingabe eine Taste oder Maustaste. Die Mausbewegung steuert den Ausgabestick.',
        'Выберите клавишу или кнопку мыши для каждого ввода контроллера. Движение мыши управляет выходным стиком.', 'Choisissez la touche ou le bouton de souris pour chaque entrée de la manette. Le mouvement de la souris dirige le stick de sortie.'),
    'Horizontal mouse sensitivity': ('水平鼠标灵敏度', 'Horizontale Mausempfindlichkeit', 'Горизонтальная чувствительность мыши', 'Sensibilité horizontale de la souris'),
    'Vertical mouse sensitivity': ('垂直鼠标灵敏度', 'Vertikale Mausempfindlichkeit', 'Вертикальная чувствительность мыши', 'Sensibilité verticale de la souris'),
    'How far the stick moves for the same horizontal mouse speed.': ('相同水平鼠标速度下摇杆的移动幅度。', 'Wie weit sich der Stick bei gleicher horizontaler Mausgeschwindigkeit bewegt.', 'Насколько отклоняется стик при той же горизонтальной скорости мыши.', 'Amplitude du stick pour une même vitesse horizontale de la souris.'),
    'How far the stick moves for the same vertical mouse speed.': ('相同垂直鼠标速度下摇杆的移动幅度。', 'Wie weit sich der Stick bei gleicher vertikaler Mausgeschwindigkeit bewegt.', 'Насколько отклоняется стик при той же вертикальной скорости мыши.', 'Amplitude du stick pour une même vitesse verticale de la souris.'),
    'Mouse response curve': ('鼠标响应曲线', 'Maus-Reaktionskurve', 'Кривая отклика мыши', 'Courbe de réponse de la souris'),
    'One is proportional. Lower values strengthen small movements. Higher values soften them.': ('1 为线性。较低的值增强小幅移动，较高的值减弱小幅移动。', 'Eins ist proportional. Niedrigere Werte verstärken kleine Bewegungen, höhere schwächen sie ab.', 'Единица означает пропорциональный отклик. Меньшие значения усиливают малые движения, большие смягчают их.', 'Un est proportionnel. Les valeurs basses renforcent les petits mouvements, les valeurs élevées les adoucissent.'),
    'Game dead zone': ('游戏死区', 'Totzone des Spiels', 'Мёртвая зона игры', 'Zone morte du jeu'),
    'Stick radius the game ignores. Small mouse movements start just outside it. Raise it if slow movement does nothing, and lower it if slow movement jumps.': (
        '游戏忽略的摇杆半径。小幅鼠标移动从其外侧开始。若慢速移动无反应，请调高；若慢速移动跳动，请调低。',
        'Stickradius, den das Spiel ignoriert. Kleine Mausbewegungen beginnen direkt außerhalb. Erhöhen Sie den Wert, wenn langsame Bewegungen nichts bewirken; senken Sie ihn, wenn sie springen.',
        'Радиус стика, который игра игнорирует. Малые движения мыши начинаются сразу за ним. Увеличьте, если медленное движение не действует, и уменьшите, если оно происходит рывком.',
        'Rayon du stick ignoré par le jeu. Les petits mouvements commencent juste au-delà. Augmentez-le si un mouvement lent ne fait rien ; réduisez-le si le mouvement lent saute.'),
    'Mouse averaging window': ('鼠标平均时间窗口', 'Mittelungsfenster der Maus', 'Окно усреднения мыши', 'Fenêtre de moyenne de la souris'),
    'Time used to measure mouse speed. Lower values respond sooner. Higher values look smoother.': ('用于测量鼠标速度的时间。较低的值响应更快，较高的值更平滑。', 'Zeit zur Messung der Mausgeschwindigkeit. Niedrigere Werte reagieren schneller, höhere wirken ruhiger.', 'Время измерения скорости мыши. Меньшие значения реагируют быстрее, большие дают более плавное движение.', 'Durée de mesure de la vitesse de la souris. Les valeurs basses réagissent plus vite, les valeurs élevées sont plus fluides.'),
    'Invert vertical mouse': ('反转鼠标垂直方向', 'Vertikale Maus umkehren', 'Инвертировать мышь по вертикали', 'Inverser la souris verticalement'),
    'Moving the mouse up looks down.': ('向上移动鼠标时视角向下。', 'Maus nach oben bewegt den Blick nach unten.', 'Движение мыши вверх направляет взгляд вниз.', 'Déplacer la souris vers le haut regarde vers le bas.'),
    'Send only controller input': ('仅发送手柄输入', 'Nur Controller-Eingaben senden', 'Отправлять только ввод контроллера', 'Envoyer uniquement les entrées de manette'),
    'While conversion is on, the destination app does not receive the original keys and mouse movement. Alt and Windows key shortcuts always work.': (
        '转换打开时，目标应用不会收到原始按键和鼠标移动。Alt 和 Windows 键快捷方式始终有效。',
        'Bei aktiver Umwandlung erhält die Zielanwendung die ursprünglichen Tasten und Mausbewegungen nicht. Tastenkürzel mit Alt und der Windows-Taste funktionieren immer.',
        'Когда преобразование включено, целевое приложение не получает исходные нажатия и движения мыши. Сочетания с Alt и Windows работают всегда.',
        'Lorsque la conversion est active, l’application cible ne reçoit pas les touches et mouvements d’origine. Les raccourcis Alt et Windows fonctionnent toujours.'),
    'The conversion toggle key is also assigned to a controller button. Choose another key.': (
        '转换开关键也分配给了手柄按钮。请选择其他按键。', 'Die Umwandlungstaste ist auch einer Controller-Taste zugewiesen. Wählen Sie eine andere Taste.',
        'Клавиша преобразования также назначена кнопке контроллера. Выберите другую.', 'La touche de conversion est aussi affectée à un bouton de manette. Choisissez une autre touche.'),
    'Calibration needs a physical controller. Choose Mirror my controller or New virtual controller first.': (
        '校准需要实体手柄。请先选择“镜像我的手柄”或“新建虚拟手柄”。', 'Die Kalibrierung benötigt einen physischen Controller. Wählen Sie zuerst „Meinen Controller spiegeln“ oder „Neuer virtueller Controller“.',
        'Для калибровки нужен физический контроллер. Сначала выберите «Дублировать мой контроллер» или «Новый виртуальный контроллер».', 'L’étalonnage nécessite une manette physique. Choisissez d’abord « Reproduire ma manette » ou « Nouvelle manette virtuelle ».'),
    'Not used': ('未使用', 'Nicht verwendet', 'Не используется', 'Non utilisé'),
    'A button': ('A 键', 'A-Taste', 'Кнопка A', 'Bouton A'), 'B button': ('B 键', 'B-Taste', 'Кнопка B', 'Bouton B'),
    'X button': ('X 键', 'X-Taste', 'Кнопка X', 'Bouton X'), 'Y button': ('Y 键', 'Y-Taste', 'Кнопка Y', 'Bouton Y'),
    'Left bumper': ('左肩键', 'Linker Bumper', 'Левый бампер', 'Gâchette haute gauche'), 'Right bumper': ('右肩键', 'Rechter Bumper', 'Правый бампер', 'Gâchette haute droite'),
    'Left trigger': ('左扳机', 'Linker Trigger', 'Левый триггер', 'Gâchette gauche'), 'Right trigger': ('右扳机', 'Rechter Trigger', 'Правый триггер', 'Gâchette droite'),
    'Left stick click': ('按下左摇杆', 'Linker Stick-Klick', 'Нажатие левого стика', 'Clic du stick gauche'), 'Right stick click': ('按下右摇杆', 'Rechter Stick-Klick', 'Нажатие правого стика', 'Clic du stick droit'),
    'View button': ('视图键', 'Ansicht-Taste', 'Кнопка «Вид»', 'Bouton Affichage'), 'Menu button': ('菜单键', 'Menü-Taste', 'Кнопка «Меню»', 'Bouton Menu'),
    'D-pad up': ('方向键上', 'Steuerkreuz oben', 'Крестовина вверх', 'Croix haut'), 'D-pad down': ('方向键下', 'Steuerkreuz unten', 'Крестовина вниз', 'Croix bas'),
    'D-pad left': ('方向键左', 'Steuerkreuz links', 'Крестовина влево', 'Croix gauche'), 'D-pad right': ('方向键右', 'Steuerkreuz rechts', 'Крестовина вправо', 'Croix droite'),
    'Move forward': ('前进', 'Vorwärts', 'Вперёд', 'Avancer'), 'Move back': ('后退', 'Rückwärts', 'Назад', 'Reculer'),
    'Move left': ('左移', 'Nach links', 'Влево', 'Aller à gauche'), 'Move right': ('右移', 'Nach rechts', 'Вправо', 'Aller à droite'),
    'Walk (half speed)': ('行走（半速）', 'Gehen (halbe Geschwindigkeit)', 'Шаг (половина скорости)', 'Marche (demi-vitesse)'),
    'Mouse wheel up': ('滚轮向上', 'Mausrad nach oben', 'Колесо вверх', 'Molette vers le haut'), 'Mouse wheel down': ('滚轮向下', 'Mausrad nach unten', 'Колесо вниз', 'Molette vers le bas'),
}
