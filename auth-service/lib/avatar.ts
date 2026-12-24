import { ApiError, type User } from '@/lib/api';
import { explain } from '@/lib/errors';

export const AVATAR_TYPES = ['image/jpeg', 'image/png', 'image/webp', 'image/gif'];
export const AVATAR_MAX = 5 * 1024 * 1024;

type Ticket = { upload_url: string; key: string; headers: Record<string, string> };

/**
 * 头像直传到存储：先要签名地址，浏览器 PUT 上去，再让后端确认。
 * 本人换（个人资料页）和管理员代换（成员详情）共用，区别只在两个接口。
 * 文件不合规或上传失败抛 Error，message 直接给人看。
 */
export async function uploadAvatar(
  file: File,
  ticket: (contentType: string, size: number) => Promise<Ticket>,
  confirm: (key: string) => Promise<{ user: User }>,
): Promise<User> {
  if (!AVATAR_TYPES.includes(file.type)) throw new Error('只支持 JPG、PNG、WebP、GIF 图片');
  if (file.size > AVATAR_MAX) throw new Error('图片不能超过 5 MB');
  const t = await ticket(file.type, file.size);
  let put: Response;
  try {
    put = await fetch(t.upload_url, { method: 'PUT', headers: t.headers, body: file });
  } catch {
    throw new Error('上传失败，请检查网络后重试');
  }
  if (!put.ok) throw new Error('上传失败，请重试');
  return (await confirm(t.key)).user;
}

/** uploadAvatar 抛出的错误说成人话：接口报错按通用规则，文件不合规、上传失败用它自己的话 */
export function avatarError(err: unknown): string {
  if (err instanceof ApiError || !(err instanceof Error)) return explain(err).message;
  return err.message;
}
