// Сгенерировано scripts/gen-icons.mjs — не правьте вручную. Новая иконка: импортируйте её из этого модуля
// так же, как из 'lucide-react', и запустите node scripts/gen-icons.mjs.
/* eslint-disable react/only-export-components -- модуль только переэкспортирует иконки */
import { createElement, forwardRef } from 'react'
import {
  Icon, type LucideIcon, type LucideProps,
  AlarmClock as AlarmClockBase,
  AlertTriangle as AlertTriangleBase,
  AppWindow as AppWindowBase,
  Archive as ArchiveBase,
  ArchiveRestore as ArchiveRestoreBase,
  ArrowDown as ArrowDownBase,
  ArrowDownToLine as ArrowDownToLineBase,
  ArrowLeft as ArrowLeftBase,
  ArrowRight as ArrowRightBase,
  ArrowUp as ArrowUpBase,
  ArrowUpCircle as ArrowUpCircleBase,
  BookOpen as BookOpenBase,
  Bot as BotBase,
  Boxes as BoxesBase,
  Braces as BracesBase,
  Brain as BrainBase,
  Building2 as Building2Base,
  Check as CheckBase,
  ChevronDown as ChevronDownBase,
  ChevronLeft as ChevronLeftBase,
  ChevronRight as ChevronRightBase,
  ChevronUp as ChevronUpBase,
  ChevronsUpDown as ChevronsUpDownBase,
  Circle as CircleBase,
  CircleCheck as CircleCheckBase,
  CircleDot as CircleDotBase,
  Clipboard as ClipboardBase,
  Clock as ClockBase,
  Cloud as CloudBase,
  CloudDownload as CloudDownloadBase,
  Code2 as Code2Base,
  Columns2 as Columns2Base,
  Container as ContainerBase,
  Copy as CopyBase,
  Download as DownloadBase,
  ExternalLink as ExternalLinkBase,
  Eye as EyeBase,
  EyeOff as EyeOffBase,
  File as FileBase,
  FileCode2 as FileCode2Base,
  FileImage as FileImageBase,
  FilePen as FilePenBase,
  FileQuestion as FileQuestionBase,
  FileText as FileTextBase,
  Folder as FolderBase,
  FolderGit2 as FolderGit2Base,
  FolderOpen as FolderOpenBase,
  FolderPlus as FolderPlusBase,
  FolderTree as FolderTreeBase,
  Gauge as GaugeBase,
  GitBranch as GitBranchBase,
  GitBranchPlus as GitBranchPlusBase,
  GitCommitHorizontal as GitCommitHorizontalBase,
  GitCompare as GitCompareBase,
  GitMerge as GitMergeBase,
  Globe as GlobeBase,
  GripVertical as GripVerticalBase,
  Hand as HandBase,
  HardDrive as HardDriveBase,
  History as HistoryBase,
  Home as HomeBase,
  ImageIcon as ImageIconBase,
  ImageOff as ImageOffBase,
  KeyRound as KeyRoundBase,
  Layers as LayersBase,
  LayoutGrid as LayoutGridBase,
  List as ListBase,
  ListChecks as ListChecksBase,
  ListFilter as ListFilterBase,
  ListOrdered as ListOrderedBase,
  ListTodo as ListTodoBase,
  ListTree as ListTreeBase,
  Loader2 as Loader2Base,
  LoaderCircle as LoaderCircleBase,
  Lock as LockBase,
  LogOut as LogOutBase,
  Maximize2 as Maximize2Base,
  Menu as MenuBase,
  MessageSquare as MessageSquareBase,
  MessageSquarePlus as MessageSquarePlusBase,
  Mic as MicBase,
  Minimize2 as Minimize2Base,
  Minus as MinusBase,
  Monitor as MonitorBase,
  Moon as MoonBase,
  MoreHorizontal as MoreHorizontalBase,
  Network as NetworkBase,
  Package as PackageBase,
  Palette as PaletteBase,
  PanelLeft as PanelLeftBase,
  PanelRight as PanelRightBase,
  Paperclip as PaperclipBase,
  Pencil as PencilBase,
  Play as PlayBase,
  Plug as PlugBase,
  Plus as PlusBase,
  Power as PowerBase,
  RefreshCw as RefreshCwBase,
  RotateCcw as RotateCcwBase,
  RotateCw as RotateCwBase,
  Rows2 as Rows2Base,
  Save as SaveBase,
  ScanText as ScanTextBase,
  Search as SearchBase,
  Send as SendBase,
  Server as ServerBase,
  Settings2 as Settings2Base,
  ShieldAlert as ShieldAlertBase,
  ShieldCheck as ShieldCheckBase,
  ShieldX as ShieldXBase,
  Shrink as ShrinkBase,
  SkipForward as SkipForwardBase,
  Smartphone as SmartphoneBase,
  Sparkles as SparklesBase,
  Square as SquareBase,
  SquarePen as SquarePenBase,
  Star as StarBase,
  Store as StoreBase,
  Sun as SunBase,
  Tag as TagBase,
  Terminal as TerminalBase,
  Timer as TimerBase,
  Trash2 as Trash2Base,
  TriangleAlert as TriangleAlertBase,
  Undo2 as Undo2Base,
  User as UserBase,
  Users as UsersBase,
  UsersRound as UsersRoundBase,
  Workflow as WorkflowBase,
  WrapText as WrapTextBase,
  Wrench as WrenchBase,
  X as XBase,
  Zap as ZapBase,
} from 'lucide-react'
import { useThemeIcons } from './theme-icons'

/** Произвольная иконка по данным (предпросмотр иконок темы). */
export { Icon }
export type { LucideIcon, LucideProps }

/** Иконка lucide, которую тема может заменить своей с тем же id. */
function themed(id: string, Base: LucideIcon): LucideIcon {
  const Themed = forwardRef<SVGSVGElement, LucideProps>((props, ref) => {
    const icon = useThemeIcons((s) => s.icons[id])
    return icon ? createElement(Icon, { ...props, ref, icon }) : createElement(Base, { ...props, ref })
  })
  Themed.displayName = Base.displayName
  return Themed as LucideIcon
}

export const AlarmClock = themed('alarm-clock', AlarmClockBase)
export const AlertTriangle = themed('triangle-exclamation-point', AlertTriangleBase)
export const AppWindow = themed('app-window', AppWindowBase)
export const Archive = themed('archive', ArchiveBase)
export const ArchiveRestore = themed('archive-arrow-up', ArchiveRestoreBase)
export const ArrowDown = themed('arrow-down', ArrowDownBase)
export const ArrowDownToLine = themed('arrow-down-to-line', ArrowDownToLineBase)
export const ArrowLeft = themed('arrow-left', ArrowLeftBase)
export const ArrowRight = themed('arrow-right', ArrowRightBase)
export const ArrowUp = themed('arrow-up', ArrowUpBase)
export const ArrowUpCircle = themed('circle-arrow-up', ArrowUpCircleBase)
export const BookOpen = themed('book-open', BookOpenBase)
export const Bot = themed('bot', BotBase)
export const Boxes = themed('boxes', BoxesBase)
export const Braces = themed('braces', BracesBase)
export const Brain = themed('brain', BrainBase)
export const Building2 = themed('building-complex', Building2Base)
export const Check = themed('check', CheckBase)
export const ChevronDown = themed('chevron-down', ChevronDownBase)
export const ChevronLeft = themed('chevron-left', ChevronLeftBase)
export const ChevronRight = themed('chevron-right', ChevronRightBase)
export const ChevronUp = themed('chevron-up', ChevronUpBase)
export const ChevronsUpDown = themed('chevrons-up-down', ChevronsUpDownBase)
export const Circle = themed('circle', CircleBase)
export const CircleCheck = themed('circle-check', CircleCheckBase)
export const CircleDot = themed('circle-dot', CircleDotBase)
export const Clipboard = themed('clipboard', ClipboardBase)
export const Clock = themed('clock', ClockBase)
export const Cloud = themed('cloud', CloudBase)
export const CloudDownload = themed('cloud-download', CloudDownloadBase)
export const Code2 = themed('code-xml', Code2Base)
export const Columns2 = themed('columns-2', Columns2Base)
export const Container = themed('container', ContainerBase)
export const Copy = themed('copy', CopyBase)
export const Download = themed('download', DownloadBase)
export const ExternalLink = themed('external-link', ExternalLinkBase)
export const Eye = themed('eye', EyeBase)
export const EyeOff = themed('eye-off', EyeOffBase)
export const File = themed('file', FileBase)
export const FileCode2 = themed('file-code-corner', FileCode2Base)
export const FileImage = themed('file-image', FileImageBase)
export const FilePen = themed('file-pen', FilePenBase)
export const FileQuestion = themed('file-question-mark', FileQuestionBase)
export const FileText = themed('file-text', FileTextBase)
export const Folder = themed('folder', FolderBase)
export const FolderGit2 = themed('folder-git-2', FolderGit2Base)
export const FolderOpen = themed('folder-open', FolderOpenBase)
export const FolderPlus = themed('folder-plus', FolderPlusBase)
export const FolderTree = themed('folder-tree', FolderTreeBase)
export const Gauge = themed('gauge', GaugeBase)
export const GitBranch = themed('git-branch', GitBranchBase)
export const GitBranchPlus = themed('git-branch-plus', GitBranchPlusBase)
export const GitCommitHorizontal = themed('git-commit-horizontal', GitCommitHorizontalBase)
export const GitCompare = themed('git-compare', GitCompareBase)
export const GitMerge = themed('git-merge', GitMergeBase)
export const Globe = themed('globe', GlobeBase)
export const GripVertical = themed('grip-vertical', GripVerticalBase)
export const Hand = themed('hand', HandBase)
export const HardDrive = themed('hard-drive', HardDriveBase)
export const History = themed('rotate-ccw-clock', HistoryBase)
export const Home = themed('house', HomeBase)
export const ImageIcon = themed('image', ImageIconBase)
export const ImageOff = themed('image-off', ImageOffBase)
export const KeyRound = themed('key-round', KeyRoundBase)
export const Layers = themed('layers', LayersBase)
export const LayoutGrid = themed('layout-grid', LayoutGridBase)
export const List = themed('list', ListBase)
export const ListChecks = themed('list-checks', ListChecksBase)
export const ListFilter = themed('list-filter', ListFilterBase)
export const ListOrdered = themed('list-ordered', ListOrderedBase)
export const ListTodo = themed('list-todo', ListTodoBase)
export const ListTree = themed('list-tree', ListTreeBase)
export const Loader2 = themed('loader-circle', Loader2Base)
export const LoaderCircle = themed('loader-circle', LoaderCircleBase)
export const Lock = themed('lock', LockBase)
export const LogOut = themed('log-out', LogOutBase)
export const Maximize2 = themed('maximize-2', Maximize2Base)
export const Menu = themed('menu', MenuBase)
export const MessageSquare = themed('message-square', MessageSquareBase)
export const MessageSquarePlus = themed('message-square-plus', MessageSquarePlusBase)
export const Mic = themed('mic', MicBase)
export const Minimize2 = themed('minimize-2', Minimize2Base)
export const Minus = themed('minus', MinusBase)
export const Monitor = themed('monitor', MonitorBase)
export const Moon = themed('moon', MoonBase)
export const MoreHorizontal = themed('ellipsis', MoreHorizontalBase)
export const Network = themed('network', NetworkBase)
export const Package = themed('package', PackageBase)
export const Palette = themed('palette', PaletteBase)
export const PanelLeft = themed('panel-left', PanelLeftBase)
export const PanelRight = themed('panel-right', PanelRightBase)
export const Paperclip = themed('paperclip', PaperclipBase)
export const Pencil = themed('pencil', PencilBase)
export const Play = themed('play', PlayBase)
export const Plug = themed('plug', PlugBase)
export const Plus = themed('plus', PlusBase)
export const Power = themed('power', PowerBase)
export const RefreshCw = themed('refresh-cw', RefreshCwBase)
export const RotateCcw = themed('rotate-ccw', RotateCcwBase)
export const RotateCw = themed('rotate-cw', RotateCwBase)
export const Rows2 = themed('rows-2', Rows2Base)
export const Save = themed('save', SaveBase)
export const ScanText = themed('scan-text', ScanTextBase)
export const Search = themed('search', SearchBase)
export const Send = themed('send', SendBase)
export const Server = themed('server', ServerBase)
export const Settings2 = themed('settings-2', Settings2Base)
export const ShieldAlert = themed('shield-exclamation-point', ShieldAlertBase)
export const ShieldCheck = themed('shield-check', ShieldCheckBase)
export const ShieldX = themed('shield-x', ShieldXBase)
export const Shrink = themed('shrink', ShrinkBase)
export const SkipForward = themed('skip-forward', SkipForwardBase)
export const Smartphone = themed('smartphone', SmartphoneBase)
export const Sparkles = themed('sparkles', SparklesBase)
export const Square = themed('square', SquareBase)
export const SquarePen = themed('square-pen', SquarePenBase)
export const Star = themed('star', StarBase)
export const Store = themed('store', StoreBase)
export const Sun = themed('sun', SunBase)
export const Tag = themed('tag', TagBase)
export const Terminal = themed('terminal', TerminalBase)
export const Timer = themed('timer', TimerBase)
export const Trash2 = themed('trash', Trash2Base)
export const TriangleAlert = themed('triangle-exclamation-point', TriangleAlertBase)
export const Undo2 = themed('undo-2', Undo2Base)
export const User = themed('user', UserBase)
export const Users = themed('users', UsersBase)
export const UsersRound = themed('users-round', UsersRoundBase)
export const Workflow = themed('workflow', WorkflowBase)
export const WrapText = themed('text-wrap', WrapTextBase)
export const Wrench = themed('wrench', WrenchBase)
export const X = themed('x', XBase)
export const Zap = themed('zap', ZapBase)

/** id всех иконок, которые может заменить тема. */
export const THEME_ICON_IDS = ["alarm-clock","app-window","archive","archive-arrow-up","arrow-down","arrow-down-to-line","arrow-left","arrow-right","arrow-up","book-open","bot","boxes","braces","brain","building-complex","check","chevron-down","chevron-left","chevron-right","chevron-up","chevrons-up-down","circle","circle-arrow-up","circle-check","circle-dot","clipboard","clock","cloud","cloud-download","code-xml","columns-2","container","copy","download","ellipsis","external-link","eye","eye-off","file","file-code-corner","file-image","file-pen","file-question-mark","file-text","folder","folder-git-2","folder-open","folder-plus","folder-tree","gauge","git-branch","git-branch-plus","git-commit-horizontal","git-compare","git-merge","globe","grip-vertical","hand","hard-drive","house","image","image-off","key-round","layers","layout-grid","list","list-checks","list-filter","list-ordered","list-todo","list-tree","loader-circle","lock","log-out","maximize-2","menu","message-square","message-square-plus","minimize-2","minus","monitor","moon","network","package","palette","panel-left","panel-right","paperclip","pencil","play","plug","plus","power","refresh-cw","rotate-ccw","rotate-ccw-clock","rotate-cw","rows-2","save","scan-text","search","send","server","settings-2","shield-check","shield-exclamation-point","shield-x","shrink","skip-forward","smartphone","sparkles","square","square-pen","star","store","sun","tag","terminal","text-wrap","timer","trash","triangle-exclamation-point","undo-2","user","users","users-round","workflow","wrench","x","zap"]
