import { expect, type Locator, type Page } from "@playwright/test";

/**
 * How the tests find the parts of the component library (antd) and the navigation bar on the page. This is the
 * only file that may mention their class names: the tests and the other helpers use the names below, e.g.
 *
 *   page.locator(ui.dialog.root).locator(ui.dialog.ok)
 *   await expectState(page.locator(ui.table.sortableHeader), "sortable")
 *
 * When a component is replaced, change its selectors here and leave the tests as they are. While the old and the
 * new component exist side by side, match both with `:is(...)` (a plain comma breaks selectors that are combined
 * with others): `root: ':is(.ant-modal, [role="dialog"])'`.
 */

const OPEN_LIST = ".ant-select-dropdown:not(.ant-select-dropdown-hidden)";
const OPEN_MENU = ".ant-dropdown:not(.ant-dropdown-hidden)";
const OPEN_TOOLTIP = ".ant-tooltip:not(.ant-tooltip-hidden)";

export const ui = {
  button: {
    primary: ".ant-btn-primary",
    /** The button that confirms, whether it is styled as primary or as dangerous. */
    primaryOrDanger: ":is(.ant-btn-dangerous, .ant-btn-primary)",
    group: ".ant-btn-group",
  },

  dialog: {
    root: ".ant-modal",
    /** Only a dialog that is on screen; a closed one can stay in the DOM. */
    open: ".ant-modal-wrap:not([style*='display: none']) .ant-modal",
    title: ".ant-modal-title",
    body: ".ant-modal-body",
    close: ".ant-modal-close",
    footer: ".ant-modal-footer",
    ok: ".ant-modal-footer .ant-btn-primary",
    cancel: ".ant-modal-footer .ant-btn:not(.ant-btn-primary)",
    anyButton: ".ant-modal-footer button",
  },

  /** The small dialog that asks for a confirmation. */
  confirm: {
    root: ".ant-modal-confirm",
    title: ".ant-modal-confirm-title",
    content: ".ant-modal-confirm-content",
    anyButton: ".ant-modal-confirm-btns .ant-btn",
  },

  select: {
    root: ".ant-select",
    enabled: ".ant-select:not(.ant-select-disabled)",
    /** The part to click to open the list. */
    trigger: ".ant-select-selector",
    searchInput: ".ant-select-selection-search-input",
    clear: ".ant-select-clear",
    /** What is chosen: one element for a single select, one per value for a multiple select. */
    value: ".ant-select-selection-item",
    /** The text of a value, without its x. */
    valueText: ".ant-select-selection-item-content",
    valueRemove: ".ant-select-selection-item-remove",
    openList: OPEN_LIST,
    /** Also matches a list that is still fading out. */
    visibleList: ".ant-select-dropdown:visible",
    option: ".ant-select-item-option",
    openOption: `${OPEN_LIST} .ant-select-item-option`,
    /** The option that Enter would choose. */
    highlightedOption: `${OPEN_LIST} .ant-select-item-option-active`,
    disabledOption: ".ant-select-item-option-disabled",
    /** Everything in the list: the options and the headings of their groups. */
    listItem: ".ant-select-item",
    emptyList: ".ant-select-item-empty",
  },

  /** A menu that opens from a button. */
  dropdown: {
    open: OPEN_MENU,
    item: ".ant-dropdown-menu-item",
    openItem: `${OPEN_MENU} .ant-dropdown-menu-item`,
    /** The item the keyboard is on. */
    activeItem: `${OPEN_MENU} .ant-dropdown-menu-item-active`,
    /** Added to the class of a menu that has its own name, to match it only while it is open. */
    whenOpen: ":not(.ant-dropdown-hidden)",
  },

  /** A menu that is always on the page, like the tags or the settings tabs. */
  menu: {
    item: ".ant-menu-item",
    submenu: ".ant-menu-submenu-popup",
  },

  tooltip: {
    root: ".ant-tooltip",
    open: OPEN_TOOLTIP,
    openText: `${OPEN_TOOLTIP} .ant-tooltip-inner`,
  },

  popover: {
    open: ".ant-popover:not(.ant-popover-hidden)",
  },

  tabs: {
    tab: ".ant-tabs-tab",
    activeTab: ".ant-tabs-tab-active",
    activePane: ".ant-tabs-tabpane-active",
    list: ".ant-tabs-nav-list",
    /** The box that cuts off the tabs that don't fit. */
    viewport: ".ant-tabs-nav-wrap",
    more: ".ant-tabs-nav-more",
    moreItem: ".ant-tabs-dropdown:not(.ant-tabs-dropdown-hidden) .ant-tabs-dropdown-menu-item",
  },

  collapse: {
    item: ".ant-collapse-item",
    openItem: ".ant-collapse-item-active",
    header: ".ant-collapse-header",
  },

  table: {
    root: ".ant-table",
    /** A row with data (not the placeholder of an empty table). */
    row: "tbody tr.ant-table-row",
    sortableHeader: "thead th.ant-table-column-has-sorters",
  },

  pagination: {
    root: ".ant-pagination",
    small: ".ant-pagination-mini",
    page: ".ant-pagination-item",
    pageNumber: (n: number) => `.ant-pagination-item-${n}`,
    activePage: ".ant-pagination-item-active",
    previous: "li.ant-pagination-prev",
    next: "li.ant-pagination-next",
    enabledNext: "li.ant-pagination-next:not(.ant-pagination-disabled)",
    firstUnlessActive: ".ant-pagination-item-1:not(.ant-pagination-item-active)",
    pageSizeSelect: ".ant-pagination-options .ant-select-selector",
  },

  input: {
    text: "input.ant-input",
    /** The box whose background shows that a value is pending. */
    box: ".ant-input",
    search: ".ant-input-search input",
    addonButton: ".ant-input-group-addon button",
    number: ".ant-input-number",
    checkbox: ".ant-checkbox-input",
  },

  radio: {
    option: ".ant-radio-wrapper",
    checked: ".ant-radio-wrapper-checked",
    disabled: ".ant-radio-wrapper-disabled",
    /** An option of a radio group drawn as a row of buttons. */
    button: ".ant-radio-button-wrapper",
  },

  form: {
    field: ".ant-form-item",
    hint: ".ant-form-item-explain",
    error: ".ant-form-item-explain-error",
  },

  datePicker: {
    root: ".ant-picker",
    openPopup: ".ant-picker-dropdown:not(.ant-picker-dropdown-hidden)",
    dayPanel: ".ant-picker-date-panel",
    /** Month and year above the calendar, e.g. "Jan2026". */
    header: ".ant-picker-header-view",
    monthButton: ".ant-picker-month-btn",
    previousMonth: ".ant-picker-header-prev-btn",
    nextMonth: ".ant-picker-header-next-btn",
    weekday: ".ant-picker-content thead th",
    cell: ".ant-picker-cell",
    cellInner: ".ant-picker-cell-inner",
    monthCell: ".ant-picker-month-panel .ant-picker-cell",
    selectedDay: ".ant-picker-cell-selected",
    rangeStart: ".ant-picker-cell-in-view.ant-picker-cell-range-start",
    rangeEnd: ".ant-picker-cell-in-view.ant-picker-cell-range-end",
    dayInRange: ".ant-picker-cell-in-view.ant-picker-cell-in-range",
    /** The days between the start of a range and the mouse, while the end is being picked. */
    dayInHoveredRange: ".ant-picker-cell-in-view.ant-picker-cell-range-hover",
    timeColumn: ".ant-picker-time-panel-column",
    selectedTime: ".ant-picker-time-panel-cell-selected",
    ok: ".ant-picker-ok button",
    now: ".ant-picker-now-btn",
  },

  notification: {
    root: ".ant-notification-notice",
    any: ":is(.ant-notification-notice, .ant-message-notice)",
    close: ".ant-notification-notice-close",
  },

  descriptions: {
    label: ".ant-descriptions-item-label",
    content: ".ant-descriptions-item-content",
  },

  /** The bar with the links to every part of the application. */
  navbar: {
    root: ".desktop-navbar",
    logo: ".desktop-navbar-logo a",
    /** On a narrow window the links are in a menu behind a button. */
    narrowToggle: ".mobile-navbar-toggle-button",
    narrowMenu: ".mobile-navbar-menu",
  },

  alert: ".ant-alert",
  badgeCount: ".ant-badge-count",
  card: ".ant-card",
  cardTitle: ".ant-card-head-title",
  listItem: ".ant-list-item",
  skeleton: ".ant-skeleton",
  spinner: ".ant-spin-spinning",
};

/** States that show on an element itself. A new component may use an attribute (`aria-selected`) instead of a class. */
const STATES = {
  alertError: /ant-alert-error/,
  buttonLoading: /ant-btn-loading/,
  buttonPrimary: /ant-btn-primary/,
  menuItemSelected: /ant-menu-item-selected/,
  optionHighlighted: /ant-select-item-option-active/,
  pagerDisabled: /ant-pagination-disabled/,
  selectBusyOrDisabled: /ant-select-(loading|disabled)/,
  selectDisabled: /ant-select-disabled/,
  sortable: /ant-table-column-has-sorters/,
  switchLoading: /ant-switch-loading/,
  timeSelected: /ant-picker-time-panel-cell-selected/,
};

export type ComponentState = keyof typeof STATES;

/** Waits until the element is in the given state. */
export async function expectState(locator: Locator, state: ComponentState) {
  await expect(locator).toHaveClass(STATES[state]);
}

/** Waits until the element is not in the given state. */
export async function expectNotState(locator: Locator, state: ComponentState) {
  await expect(locator).not.toHaveClass(STATES[state]);
}

/** With a menu opened from its button by the keyboard: puts the keyboard on the first item. */
export async function focusFirstMenuItem(page: Page) {
  // antd leaves the focus on the button; Tab moves it into the menu. A menu that takes the focus itself needs neither
  await page.keyboard.press("Tab");
  await page.keyboard.press("ArrowDown");
}
