import { lazy } from "react";
import { CalendarDays, ClipboardList, Download, FileText, FolderOpen, Inbox, LayoutDashboard, MessageCircle, Plus, RefreshCw, ScrollText, Upload } from "lucide-react";
import LeaveForecast from "./LeaveForecast";
import Dashboard from "./Dashboard";

function lazyTool(loader) {
  const Component = lazy(loader);
  Component.preload = loader;
  return Component;
}

const RecordsWorkspace = lazyTool(() => import("./RecordsWorkspace"));
const FeedbackWorkspace = lazyTool(() => import("./FeedbackWorkspace"));
const FileManager = lazyTool(() => import("./FileManager"));
const SopWorkspace = lazyTool(() => import("./SopWorkspace"));
const AskWorkspace = lazyTool(() => import("./AskWorkspace"));
const ActivityLog = lazyTool(() => import("./ActivityLog"));

function SearchActions({ recordsRef, recordsImporting, searchTab }) {
  return (
    <>
      <button className="ghost" type="button" onClick={() => recordsRef.current?.openUpload()} disabled={recordsImporting}>
        <Upload size={16} />
        {recordsImporting ? "Importing..." : searchTab === "delcl" || searchTab === "debosch" ? "Import Excel" : "Import CSV"}
      </button>
      {searchTab === "prefill" ? null : (
        <button className="primary" type="button" onClick={() => recordsRef.current?.openNew()}>
          <Plus size={16} />
          Add record
        </button>
      )}
    </>
  );
}

function DashboardActions({ dashRef, dashImporting, dashPage, lclRef, lclImporting, gcaRef, gcaImporting }) {
  if (dashPage === "lcl") {
    return (
      <button className="primary" type="button" onClick={() => lclRef.current?.openImport()} disabled={lclImporting}>
        <Upload size={16} />
        {lclImporting ? "Importing..." : "Update data"}
      </button>
    );
  }
  if (dashPage === "gca") {
    return (
      <button className="primary" type="button" onClick={() => gcaRef.current?.openImport()} disabled={gcaImporting}>
        <Upload size={16} />
        {gcaImporting ? "Importing..." : "Re-import"}
      </button>
    );
  }
  return (
    <>
      <button className="primary" type="button" onClick={() => dashRef.current?.exportPdf()}>
        <Download size={16} />
        Export to PDF
      </button>
      <button className="ghost" type="button" onClick={() => dashRef.current?.openAppend()} disabled={dashImporting}>
        <Upload size={16} />
        {dashImporting ? "Uploading..." : "Append CSV"}
      </button>
      <button className="primary" type="button" onClick={() => dashRef.current?.openUpload()} disabled={dashImporting}>
        <Upload size={16} />
        {dashImporting ? "Uploading..." : "Upload CSV"}
      </button>
    </>
  );
}

function FeedbackActions({ feedbackRef }) {
  return (
    <>
      <button className="ghost" type="button" onClick={() => feedbackRef.current?.exportReport()}>
        <Download size={16} />
        Export report
      </button>
      <button className="primary" type="button" onClick={() => feedbackRef.current?.openNew()}>
        <Plus size={16} />
        New case
      </button>
    </>
  );
}

function FilesActions({ filesRef }) {
  return (
    <button className="primary" type="button" onClick={() => filesRef.current?.openUpload()}>
      <Upload size={16} />
      Upload file
    </button>
  );
}

function SopsActions({ sopsRef }) {
  return (
    <button className="primary" type="button" onClick={() => sopsRef.current?.openNew()}>
      <Plus size={16} />
      New SOP
    </button>
  );
}

function AskActions({ askRef, askReindexing }) {
  return (
    <button className="ghost" type="button" onClick={() => askRef.current?.reindex()} disabled={askReindexing}>
      <RefreshCw size={16} />
      {askReindexing ? "Rebuilding..." : "Rebuild index"}
    </button>
  );
}

export const TOOLS = [
  {
    id: "leave",
    label: "Leave Forecast",
    title: "Leave Forecast",
    layer: "Leave tool",
    icon: CalendarDays,
    Workspace: LeaveForecast,
  },
  {
    id: "dashboard",
    label: "Dashboard",
    title: "Dashboard",
    layer: "Ops tool",
    icon: LayoutDashboard,
    Workspace: Dashboard,
    Actions: DashboardActions,
  },
  {
    id: "records",
    label: "SearchBar",
    title: "AutoRatingSearchBar",
    layer: "Search tool",
    icon: FileText,
    Workspace: RecordsWorkspace,
    Actions: SearchActions,
  },
  {
    id: "feedback",
    label: "BadCases",
    title: "BadCases",
    layer: "Case tool",
    icon: Inbox,
    Workspace: FeedbackWorkspace,
    Actions: FeedbackActions,
  },
  {
    id: "files",
    label: "Files",
    title: "Files",
    layer: "Library tool",
    icon: FolderOpen,
    Workspace: FileManager,
    Actions: FilesActions,
  },
  {
    id: "sops",
    label: "SOPs",
    title: "SOPs",
    layer: "Process tool",
    icon: ClipboardList,
    Workspace: SopWorkspace,
    Actions: SopsActions,
    hidden: true, // unfinished — keep out of sidebar
  },
  {
    id: "ask",
    label: "Ask",
    title: "Ask",
    layer: "Knowledge tool",
    icon: MessageCircle,
    Workspace: AskWorkspace,
    Actions: AskActions,
    hidden: true, // unfinished — keep out of sidebar
  },
  {
    id: "logs",
    label: "Activity log",
    title: "Activity log",
    layer: "Audit tool",
    icon: ScrollText,
    Workspace: ActivityLog,
  },
];

export const TOOL_BY_ID = Object.fromEntries(TOOLS.map((tool) => [tool.id, tool]));
