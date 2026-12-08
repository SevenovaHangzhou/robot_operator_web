export function controlHoldersText(holders) {
  const names = {arm: '双臂/升降', head: '头部', chassis: '底盘', jog: '末端点动'};
  return holders?.length
    ? '控制权：' + holders.map(h => `${h.ip || '地址未知'} · ${names[h.page] || h.page}`).join('；')
    : '无网页持有控制权';
}
