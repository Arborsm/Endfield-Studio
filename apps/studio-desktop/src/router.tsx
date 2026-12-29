import { lazy, Suspense } from 'react';
import { createRootRoute, createRoute, createRouter, Outlet } from '@tanstack/react-router';
import { Spinner } from '@fluentui/react-components';
import { Shell } from './components/Shell';
import { HomePage } from './pages/home/HomePage';

// Route-level code splitting: keeps Three.js (~750 KB) and secondary pages
// out of the initial entry chunk for noticeably faster app startup.
const DepsPage = lazy(() =>
  import('./pages/deps/DepsPage').then((m) => ({ default: m.DepsPage })),
);
const LogsPage = lazy(() =>
  import('./pages/logs/LogsPage').then((m) => ({ default: m.LogsPage })),
);
const WorkspacePage = lazy(() =>
  import('./pages/workspace/WorkspacePage').then((m) => ({ default: m.WorkspacePage })),
);
const QueuePage = lazy(() =>
  import('./pages/queue/QueuePage').then((m) => ({ default: m.QueuePage })),
);
const LibraryPage = lazy(() =>
  import('./pages/library/LibraryPage').then((m) => ({ default: m.LibraryPage })),
);
const ViewerPage = lazy(() =>
  import('./pages/viewer/ViewerPage').then((m) => ({ default: m.ViewerPage })),
);
const WorkshopPage = lazy(() =>
  import('./pages/workshop/WorkshopPage').then((m) => ({ default: m.WorkshopPage })),
);
const GamebananaPage = lazy(() =>
  import('./pages/gamebanana/GamebananaPage').then((m) => ({ default: m.GamebananaPage })),
);
const GbDetailPage = lazy(() =>
  import('./pages/gamebanana/GbDetailPage').then((m) => ({ default: m.GbDetailPage })),
);
const EcosystemOverviewPage = lazy(() =>
  import('./pages/overview/EcosystemOverviewPage').then((m) => ({
    default: m.EcosystemOverviewPage,
  })),
);
const BemConvertPage = lazy(() =>
  import('./pages/bem/BemConvertPage').then((m) => ({ default: m.BemConvertPage })),
);

const RouteFallback = (
  <div
    style={{
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      height: '100%',
      minHeight: 220,
    }}
  >
    <Spinner size="medium" />
  </div>
);

const rootRoute = createRootRoute({
  component: () => (
    <Shell>
      <Suspense fallback={RouteFallback}>
        <Outlet />
      </Suspense>
    </Shell>
  ),
});

const homeRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/',
  component: () => <LibraryPage ecosystem="eff" />,
});
const effOverviewRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/eco/eff/overview',
  component: HomePage,
});
const effLibraryRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/eco/eff/library',
  component: () => <LibraryPage ecosystem="eff" />,
});
const efmiOverviewRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/eco/efmi/overview',
  component: () => <EcosystemOverviewPage ecosystem="efmi" />,
});
const efmiLibraryRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/eco/efmi/library',
  component: () => <LibraryPage ecosystem="efmi" />,
});
const bemOverviewRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/eco/bem/overview',
  component: () => <EcosystemOverviewPage ecosystem="bem" />,
});
const bemConvertRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/eco/bem/convert',
  component: BemConvertPage,
});
const bemQueueRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/eco/bem/queue',
  component: () => <QueuePage targetEcosystem="bem" />,
});
const bemLibraryRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/eco/bem/library',
  component: () => <LibraryPage ecosystem="bem" />,
});

const depsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/deps',
  component: DepsPage,
  validateSearch: (search: Record<string, unknown>): { tab?: string } => ({
    tab: typeof search.tab === 'string' && search.tab ? search.tab : undefined,
  }),
});
const workspaceRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/workspace',
  component: WorkspacePage,
});
const queueRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/queue',
  component: () => <QueuePage targetEcosystem="eff" />,
});
const libraryRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/library',
  component: () => <LibraryPage ecosystem="eff" />,
});
const viewerRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/viewer',
  component: ViewerPage,
});
const texturesRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/textures',
  component: lazy(() => import('./pages/textures/TexturesPage')),
});
const workshopRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/workshop',
  component: WorkshopPage,
});
const gamebananaRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/gamebanana',
  component: GamebananaPage,
});
const gamebananaDetailRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/gamebanana/$modId',
  component: GbDetailPage,
  validateSearch: (search: Record<string, unknown>): { model?: string } => ({
    model: typeof search.model === 'string' && search.model ? search.model : undefined,
  }),
});
const logsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/logs',
  component: LogsPage,
});

const routeTree = rootRoute.addChildren([
  homeRoute,
  effOverviewRoute,
  effLibraryRoute,
  efmiOverviewRoute,
  efmiLibraryRoute,
  bemOverviewRoute,
  bemConvertRoute,
  bemQueueRoute,
  bemLibraryRoute,
  workspaceRoute,
  queueRoute,
  libraryRoute,
  viewerRoute,
  texturesRoute,
  workshopRoute,
  gamebananaRoute,
  gamebananaDetailRoute,
  depsRoute,
  logsRoute,
]);

export const router = createRouter({ routeTree });

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router;
  }
}
