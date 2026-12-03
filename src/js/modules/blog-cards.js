import { blogPosts, getBlogPostImage, getBlogPostImageFit } from './blog-data.js';

export { retiredBlogPosts } from './blog-data.js';

// The production build serializes this projection so the landing page can load
// cards without also downloading every article body.
export const blogCards = blogPosts.map(post => ({
  id: post.id,
  title: post.title,
  kicker: post.kicker,
  summary: post.summary,
  readerPromise: post.readerPromise,
  tags: post.tags,
  date: post.date,
  readTime: post.readTime,
  image: getBlogPostImage(post),
  imageFit: getBlogPostImageFit(post),
}));
