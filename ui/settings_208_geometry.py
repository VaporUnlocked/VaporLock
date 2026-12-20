"""Uniform reference proportions with independent menu and preview regions."""
from __future__ import annotations

from dataclasses import dataclass
from PySide6.QtCore import QRect, Qt


def visual_scale(center):
    return max(1., float(getattr(center, '_settings208_visual_scale', 1.)))


def effective_scale(center):
    """Use the user's preference without overwriting it with the visual zoom."""
    owner = getattr(center, '_live_owner', None)
    return float(getattr(owner, '_scale', '1')) * visual_scale(center)


@dataclass(frozen=True)
class PageSlots:
    main: QRect
    choice: QRect | None
    preview: QRect | None
    detail: QRect | None
    fields_visible: bool
    compact: bool
    gap: int


def _present(widget):
    return widget is not None and (not widget.isHidden() or bool(widget.property('settings208LayoutHidden')))


def page_slots(page):
    """Choose a preview dock before laying out any transient menus.

    The HTML has 958 units to the right of the rail. Leave its 20-unit
    inset intact on wide displays. Extra width belongs between the panes.
    """
    scale = float(page.text_scale)
    unit = lambda value: round(value * scale)
    gap, top = unit(12), unit(10)
    drawer = page.columns._drawer
    choice = getattr(page, '_settings208_choice_panel', None)
    preview = getattr(page, '_settings208_preview_panel', None)
    choice = choice if _present(choice) else None
    preview = preview if _present(preview) else None
    detail = drawer if _present(drawer) and drawer not in (preview, choice) else None

    field_width = unit(374)
    preview_width = unit(296)
    # Reserve a usable choice column even when the menu is closed. Its
    # appearance must never send the preview to a different part of the page.
    compact = page.width() < unit(20 + 382 + 12 + 184 + 12 + 296 + 7)
    left = unit(12 if compact else 20)
    right = int(detail.property('settings208DrawerRight') or 13) if detail is not None else 13
    end = max(left + 1, page.width() - unit(12 if compact else right))
    bottom = max(top + 1, page.height() - unit(12))
    height = bottom - top
    preview_rect = None
    if preview is not None:
        if compact:
            preview_height = max(1, min(unit(382), round(height * .40),
                                        max(88, height - gap - unit(128)), height - gap - 1))
            if page.section == 'Aim assist':
                # Preserve the 3 cards at fractional display scales when both
                # panes fit by taking a few pixels off the bottom preview.
                cards = sum(unit(n) for n in (39, 8, 129, 8, 193, 10, 161))
                preview_height = min(preview_height, max(unit(180), height - gap - cards))
            width = min(preview_width, end - left)
            preview_rect = QRect((page.width() - width) // 2, bottom - preview_height, width, preview_height)
            bottom = max(top + 1, preview_rect.y() - gap)
        else:
            # The reference preview has a 7-unit right inset. The Response
            # drawer is wider and uses 13 units instead.
            preview_rect = QRect(page.width() - unit(7) - preview_width, top, preview_width,
                                 max(1, min(unit(552), page.height() - 2 * top)))
            end = preview_rect.left() - gap
    height = bottom - top
    width = field_width
    if page.section != 'Aim assist' and not (choice or detail or preview):
        width = unit(760)
    main = QRect(left, top, min(width, end - left), height)
    fields_visible = True
    detail_rect = choice_rect = None

    if detail is not None:
        detail_width = min(unit(int(detail.property('settings208DrawerWidth') or 382)), end - left)
        detail_top = unit(int(detail.property('settings208DrawerTop') or 11))
        preferred = unit(int(detail.property('settings208DrawerHeight') or 549))
        detail_height = max(1, min(preferred, bottom - detail_top + (unit(2) if not compact else 0)))
        detail_rect = QRect(end - detail_width, detail_top, detail_width, detail_height)
        on_detail = choice is not None and choice.property('settings208FromDetail')
        if choice is not None and not on_detail:
            detail_rect = None
        elif on_detail or detail_rect.x() < main.right() + 1 + gap:
            detail_rect.moveLeft(left)
            fields_visible = False

    if choice is not None:
        host = detail_rect if detail_rect is not None else main
        x = host.right() + 1 + gap
        if end - x < unit(164):
            # At extreme accessibility scales even the main card fills the
            # entire dock. Back restores the same page, focus and draft.
            x = left
            fields_visible = False
            detail_rect = None
        width = main.width() if x == left else min(unit(296), end - x)
        preferred = getattr(choice, 'height_for_width', None)
        choice_height = min(height, preferred(width, scale)) if preferred else height
        choice_rect = QRect(x, top, width, choice_height)
    return PageSlots(main, choice_rect, preview_rect, detail_rect, fields_visible, compact, gap)


def prepare_page(page):
    slots = page_slots(page)
    main = slots.main
    page.outer.setSpacing(round((8 if page.section == 'Aim assist' else 4) * page.text_scale))
    page.outer.setContentsMargins(main.x(), main.y(),
        max(0, page.width() - main.right() - 1), max(0, page.height() - main.bottom() - 1))
    page.outer.setAlignment(Qt.AlignmentFlag.AlignTop)
    # Only the settings table grows a second column. The reference header
    # stops at the first column even while a second card is visible.
    page.section_bar.setMaximumWidth(min(main.width(), round(374 * page.text_scale)))
    page.columns.setMaximumWidth(main.width())
    page.columns.setProperty('settings208AvailableWidth', main.width())
    page.columns.setProperty('settings208ForceOneColumn', page.section == 'Aim assist' or main.width() < round(760 * page.text_scale))
    page.section_bar.setVisible(slots.fields_visible)
    if (tabs := getattr(page, 'workflow_bar', None)) is not None:
        tabs.setMaximumWidth(page.section_bar.maximumWidth())
        tabs.setVisible(slots.fields_visible)
    page.columns.setVisible(slots.fields_visible)
    page._settings208_slots = slots
    return slots
