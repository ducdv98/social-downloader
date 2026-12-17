import { Routes } from '@angular/router';

export const routes: Routes = [
  { path: '', loadComponent: () => import('../save/save-page').then((m) => m.SavePage) },
  {
    path: 'settings',
    loadComponent: () => import('../settings/settings-page').then((m) => m.SettingsPage),
  },
];
