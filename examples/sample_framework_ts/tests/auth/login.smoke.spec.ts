import { test } from '../../testFixtures/base.fixture';
import { LoginPage } from '../../pages/LoginPage';
import { DashboardPage } from '../../pages/DashboardPage';

test('valid login reaches inventory', async ({ app }) => {
  const loginPage = new LoginPage(app.page);
  const dashboardPage = new DashboardPage(app.page);

  await loginPage.open('https://www.saucedemo.com/');
  await loginPage.enterUsername('standard_user');
  await loginPage.enterPassword('secret_sauce');
  await loginPage.clickLoginButton();
  await dashboardPage.verifyInventoryVisible();
});
