import { Navigate } from 'react-router-dom';
import Dashboard from '../pages/Dashboard';
import POS from '../pages/POS';
import { usePOSStore } from '../store/pos-store';
import { canTakeOrders, canViewDashboard } from '../lib/permissions';

/** The dashboard for cashiers and managers; waiters go to their tables. */
export function DashboardRoute() {
  const posProfile = usePOSStore((state) => state.posProfile);
  if (!posProfile) return null;
  return canViewDashboard(posProfile) ? <Dashboard /> : <Navigate to="/tables" replace />;
}

/** Where the POS opens: the dashboard for cashiers and managers, the tables for waiters. */
export function HomeRedirect() {
  const posProfile = usePOSStore((state) => state.posProfile);
  if (!posProfile) return null;
  return <Navigate to={canViewDashboard(posProfile) ? '/dashboard' : '/tables'} replace />;
}

/** The menu, for those who take orders; cashiers go to the orders to settle them. */
export function MenuRoute() {
  const posProfile = usePOSStore((state) => state.posProfile);
  if (!posProfile) return null;
  return canTakeOrders(posProfile) ? <POS /> : <Navigate to="/orders" replace />;
}
